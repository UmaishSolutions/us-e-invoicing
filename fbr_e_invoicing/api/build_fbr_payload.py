import frappe
from frappe import _
from frappe.utils import cint, cstr, flt, formatdate, strip_html

from fbr_e_invoicing.api.fbr_reference import (
    get_hs_code_uoms,
    get_live_registration_type,
    map_uom,
    normalise_province,
    normalise_tax_id,
)
from fbr_e_invoicing.api.fbr_tax import (
    EXTRA_TAX,
    FED,
    FURTHER_TAX,
    SALES_TAX,
    SALES_TAX_WITHHELD,
    get_item_taxes,
    has_sales_tax_row,
)


# ============================================================
# FBR CONFIGURATION
# ============================================================

STANDARD_RATE_SALE_TYPE = "Goods at standard rate (default)"
STANDARD_RATE_SCENARIO_IDS = {"SN001", "SN002", "SN026"}

REDUCED_RATE_SALE_TYPE = "Goods at Reduced Rate"
REDUCED_RATE_SCENARIO_IDS = {"SN005", "SN028"}

THIRD_SCHEDULE_SALE_TYPE = "3rd Schedule Goods"
THIRD_SCHEDULE_SCENARIO_IDS = {"SN008", "SN027"}

EXEMPT_SALE_TYPE = "exempt goods"

SANDBOX_MODE_LABEL = "Sandbox Testing"
PRODUCTION_MODE_LABEL = "Production"

MODE_SANDBOX = "sandbox"
MODE_PRODUCTION = "production"

FBR_MODE_MAP = {
    SANDBOX_MODE_LABEL.casefold(): MODE_SANDBOX,
    PRODUCTION_MODE_LABEL.casefold(): MODE_PRODUCTION,
}


# ============================================================
# FBR MODE VALIDATION
# ============================================================

def _mode_error_message(company, configured_mode=None):
    configured = (configured_mode or "").strip()
    configured_display = configured or "blank"
    company_label = company or "(no company)"

    return (
        f"Invalid FBR Mode on Company '{company_label}'. "
        f"Current value: '{configured_display}'. "
        f"Open Company -> FBR tab and set Mode to "
        f"'{SANDBOX_MODE_LABEL}' or '{PRODUCTION_MODE_LABEL}'."
    )


def _resolve_fbr_mode_or_throw(company=None):
    from fbr_e_invoicing.utils import _get_fbr_mode

    configured_mode = _get_fbr_mode(company)
    normalized_mode = (configured_mode or "").strip().casefold()

    mode = FBR_MODE_MAP.get(normalized_mode)

    if not mode:
        raise frappe.ValidationError(
            _mode_error_message(company, configured_mode)
        )

    return mode


# ============================================================
# ENTRY POINTS
# ============================================================

SUPPORTED_DOCTYPES = ("Sales Invoice", "POS Invoice")


@frappe.whitelist()
def build_fbr_payload(sales_invoice_name: str):
    """Preview of the Sales Invoice payload. Nothing is sent to FBR."""
    frappe.has_permission("Sales Invoice", "read", doc=sales_invoice_name, throw=True)
    return build_invoice_payload(frappe.get_doc("Sales Invoice", sales_invoice_name))


@frappe.whitelist()
def build_pos_fbr_payload(pos_invoice_name: str):
    """Preview of the POS Invoice payload. Nothing is sent to FBR."""
    frappe.has_permission("POS Invoice", "read", doc=pos_invoice_name, throw=True)
    return build_invoice_payload(frappe.get_doc("POS Invoice", pos_invoice_name))


def is_adjustment_note(doc):
    """Returns and debit notes both go to FBR as a Debit Note against the original."""
    return bool(cint(doc.get("is_return")) or cint(doc.get("is_debit_note")))


def get_original_fbr_invoice_number(doc):
    if not doc.get("return_against"):
        return ""
    return cstr(
        frappe.db.get_value(doc.doctype, doc.return_against, "custom_fbr_invoice_number")
    ).strip()


def get_not_reportable_reason(doc):
    """Why an otherwise fine invoice cannot be reported to FBR (yet). "" when it can."""
    if cint(doc.get("is_consolidated")):
        return _(
            "This invoice consolidates POS Invoices that are reported to FBR individually."
        )
    if is_adjustment_note(doc) and not get_original_fbr_invoice_number(doc):
        if not doc.get("return_against"):
            return _("A return or debit note needs the original invoice in Return Against.")
        return _(
            "The original invoice {0} has no FBR Invoice Number. Post it to FBR first."
        ).format(doc.return_against)
    return ""


# ============================================================
# SELLER AND BUYER
# ============================================================


def _get_seller(doc):
    company = frappe.db.get_value(
        "Company", doc.company, ["company_name", "tax_id"], as_dict=True
    ) or frappe._dict()
    return {
        "sellerNTNCNIC": normalise_tax_id(company.tax_id),
        "sellerBusinessName": company.company_name or doc.company or "",
        "sellerProvince": normalise_province(doc.get("custom_province")),
        "sellerAddress": _get_party_address_text(
            "Company", doc.company, doc.get("company_address")
        ),
    }


def _get_buyer(doc, allow_remote=False):
    fields = ["customer_name", "tax_id"]
    for fieldname in ("ntn", "nic", "custom_province", "custom_fbr_registration_type"):
        if frappe.db.has_column("Customer", fieldname):
            fields.append(fieldname)
    customer = (
        frappe.db.get_value("Customer", doc.customer, fields, as_dict=True)
        if doc.customer
        else None
    ) or frappe._dict()

    tax_id = normalise_tax_id(customer.tax_id or customer.ntn or customer.nic)
    registration = get_live_registration_type(tax_id, doc.company) if allow_remote else None
    registration = (
        registration
        or customer.custom_fbr_registration_type
        or ("Registered" if tax_id else "Unregistered")
    )

    return {
        "buyerNTNCNIC": tax_id,
        "buyerBusinessName": customer.customer_name or doc.customer_name or "",
        "buyerProvince": normalise_province(doc.tax_category)
        or normalise_province(customer.custom_province),
        "buyerAddress": _get_party_address_text(
            "Customer", doc.customer, doc.get("customer_address")
        ),
        "buyerRegistrationType": registration,
    }


# ============================================================
# MAIN PAYLOAD GENERATOR
# ============================================================


def build_invoice_payload(doc, allow_remote=False):
    """Build the FBR Digital Invoicing payload of a Sales or POS Invoice.

    Amounts are in company currency and always positive. `allow_remote` permits
    live FBR lookups (buyer registration, UOMs of an HS Code) and is meant for
    background jobs, not for previews or validation.
    """
    if doc.doctype not in SUPPORTED_DOCTYPES:
        frappe.throw(_("Unsupported document type for FBR: {0}").format(doc.doctype))

    fbr_mode = _resolve_fbr_mode_or_throw(doc.company)
    adjustment = is_adjustment_note(doc)
    buyer = _get_buyer(doc, allow_remote)

    payload = {
        "invoiceType": "Debit Note" if adjustment else "Sale Invoice",
        "invoiceDate": formatdate(doc.posting_date, "yyyy-mm-dd"),
        **_get_seller(doc),
        **buyer,
        "invoiceRefNo": get_original_fbr_invoice_number(doc) if adjustment else "",
        "items": [],
    }

    if fbr_mode == MODE_SANDBOX:
        payload["scenarioId"] = _get_sandbox_scenario(doc, buyer["buyerRegistrationType"])

    item_taxes = get_item_taxes(doc)
    sales_tax_charged = has_sales_tax_row(doc)
    for row in doc.items or []:
        payload["items"].append(
            _build_item(doc, row, item_taxes[row.name], sales_tax_charged, allow_remote)
        )
    return payload


def _get_sandbox_scenario(doc, registration_type):
    sale_type = doc.items[0].custom_sale_type if doc.items else ""
    scenario_id = get_scenario_id(sale_type)
    if not scenario_id:
        raise frappe.ValidationError(
            _(
                "Unable to resolve Scenario ID for Sandbox Testing mode. "
                "Please configure a valid FBR Sale Type."
            )
        )
    if scenario_id in ("SN001", "SN002"):
        return "SN001" if registration_type == "Registered" else "SN002"
    return scenario_id


def _build_item(doc, row, taxes, sales_tax_charged, allow_remote):
    sign = -1 if cint(doc.get("is_return")) else 1
    if flt(row.qty) * sign <= 0:
        raise frappe.ValidationError(
            _("Invalid quantity for item {0}: {1}").format(row.item_code, row.qty)
        )

    item = _get_item_fbr_details(row.item_code)
    sale_type = cstr(row.custom_sale_type).strip()
    payload_sale_type = map_sale_type_for_payload(sale_type, get_scenario_id(sale_type))
    amounts = taxes["amounts"]
    template_rate = _first_item_tax_rate(row.item_tax_template)

    value = flt(abs(flt(row.base_net_amount)), 2)
    retail_value = 0.0
    if payload_sale_type == THIRD_SCHEDULE_SALE_TYPE:
        retail_value = flt(
            flt(item.custom_fbr_retail_price) * abs(flt(row.stock_qty) or flt(row.qty)), 2
        )

    if sales_tax_charged:
        sales_tax = amounts.get(SALES_TAX, 0.0)
        # An "Actual" tax row carries no rate, the item's own template does.
        rate = taxes["rates"].get(SALES_TAX, template_rate)
    else:
        rate = template_rate
        sales_tax = flt((retail_value or value) * rate / 100.0, 2)

    further_tax = amounts.get(FURTHER_TAX, 0.0)
    extra_tax = amounts.get(EXTRA_TAX, 0.0)
    fed = amounts.get(FED, 0.0)
    uom, quantity = _get_uom_and_quantity(doc, row, allow_remote)

    return {
        "hsCode": row.custom_hs_code or "",
        "productDescription": strip_html(
            cstr(row.description or row.item_name or row.item_code)
        ).strip(),
        "rate": "Exempt"
        if payload_sale_type.casefold() == EXEMPT_SALE_TYPE
        else format_rate(rate),
        "uoM": uom,
        "quantity": quantity,
        "totalValues": flt(value + sales_tax + further_tax + extra_tax + fed, 2),
        "valueSalesExcludingST": value,
        "fixedNotifiedValueOrRetailPrice": retail_value,
        "salesTaxApplicable": sales_tax,
        # FBR accepts either zero or the full sales tax here.
        "salesTaxWithheldAtSource": sales_tax if amounts.get(SALES_TAX_WITHHELD) else 0.0,
        # FBR expects this to be empty, not zero, when it does not apply.
        "extraTax": extra_tax or "",
        "furtherTax": further_tax,
        "sroScheduleNo": cstr(item.custom_fbr_sro_schedule_no).strip(),
        "fedPayable": fed,
        "discount": flt(
            abs(flt(row.discount_amount) * flt(row.qty)) * (flt(doc.conversion_rate) or 1), 2
        ),
        "saleType": payload_sale_type,
        "sroItemSerialNo": cstr(item.custom_fbr_sro_item_serial_no).strip(),
    }


def _get_item_fbr_details(item_code):
    fields = [
        fieldname
        for fieldname in (
            "custom_fbr_retail_price",
            "custom_fbr_sro_schedule_no",
            "custom_fbr_sro_item_serial_no",
        )
        if frappe.db.has_column("Item", fieldname)
    ]
    if not (item_code and fields):
        return frappe._dict()
    return frappe.db.get_value("Item", item_code, fields, as_dict=True) or frappe._dict()


def _get_uom_and_quantity(doc, row, allow_remote):
    """Stock UOM with stock quantity, or the selling UOM if only that suits the HS Code."""
    stock = (
        map_uom(row.stock_uom or row.uom),
        flt(abs(flt(row.stock_qty) or flt(row.qty)), 4),
    )
    selling = (map_uom(row.uom or row.stock_uom), flt(abs(flt(row.qty)), 4))

    allowed = {
        uom.casefold()
        for uom in get_hs_code_uoms(row.custom_hs_code, doc.company, allow_remote)
    }
    if allowed and stock[0].casefold() not in allowed and selling[0].casefold() in allowed:
        return selling
    return stock


# ============================================================
# RATE FORMATTER
# ============================================================

def format_rate(tax_rate):

    value = flt(tax_rate, 4)

    if value.is_integer():
        return f"{int(value)}%"

    return f"{value}%"


# ============================================================
# FBR SCENARIO ID
# ============================================================

def get_scenario_id(sale_type):

    normalized_sale_type = (
        sale_type or ""
    ).strip()

    if not normalized_sale_type:
        return ""

    try:

        scenario_id = frappe.db.get_value(
            "FBR Sale Type",
            {
                "name": normalized_sale_type
            },
            "scenario_id"
        )

        return scenario_id or ""

    except Exception:

        return ""


# ============================================================
# SALE TYPE MAPPING
# ============================================================

def map_sale_type_for_payload(
    sale_type,
    scenario_id
):

    normalized_sale_type = (
        sale_type or ""
    ).strip()

    if not normalized_sale_type:
        return ""

    if scenario_id in STANDARD_RATE_SCENARIO_IDS:
        return STANDARD_RATE_SALE_TYPE

    if scenario_id in REDUCED_RATE_SCENARIO_IDS:
        return REDUCED_RATE_SALE_TYPE

    if scenario_id in THIRD_SCHEDULE_SCENARIO_IDS:
        return THIRD_SCHEDULE_SALE_TYPE

    return normalized_sale_type


# ============================================================
# PARTY ADDRESS FETCHING
# ============================================================

def _get_party_address_text(
    link_doctype,
    link_name,
    address_name=None
):
    """Address chosen on the invoice, else the party's primary / latest address."""

    if not (link_doctype and link_name):
        return ""

    address_names = [address_name] if address_name else frappe.get_all(
        "Dynamic Link",
        filters={
            "parenttype": "Address",
            "link_doctype": link_doctype,
            "link_name": link_name,
        },
        pluck="parent",
        limit=50
    )

    if not address_names:
        return ""

    addresses = frappe.get_all(
        "Address",
        filters={
            "name": ["in", address_names],
            **({} if address_name else {"disabled": 0}),
        },
        fields=[
            "name",
            "address_line1",
            "address_line2",
            "city",
            "state",
            "pincode",
            "is_primary_address",
            "creation",
        ],
        order_by="is_primary_address desc, creation desc",
        limit=1
    )

    if not addresses:
        return ""

    address = addresses[0]

    parts = [
        address.get("address_line1"),
        address.get("address_line2"),
        address.get("city"),
        address.get("state"),
        address.get("pincode"),
    ]

    return ", ".join(
        [part for part in parts if part]
    )


# ============================================================
# ITEM TAX TEMPLATE RATE
# ============================================================

def _first_item_tax_rate(
    item_tax_template_name
):

    if not item_tax_template_name:
        return 0.0

    try:

        item_tax_template = frappe.get_doc(
            "Item Tax Template",
            item_tax_template_name
        )

        if (
            getattr(item_tax_template, "taxes", None)
            and len(item_tax_template.taxes) > 0
        ):

            return flt(
                item_tax_template.taxes[0].tax_rate
            )

    except Exception:

        frappe.logger().exception(
            "Unable to fetch Item Tax Template rate: "
            f"{item_tax_template_name}"
        )

    return 0.0
