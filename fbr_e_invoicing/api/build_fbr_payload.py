from html import unescape

import frappe
from frappe import _
from frappe.utils import cint, cstr, flt, formatdate, strip_html

from fbr_e_invoicing.api.fbr_advance import (
    get_advance_share,
    get_unreported_advance,
    is_covered_by_advances,
)
from fbr_e_invoicing.api.fbr_reference import (
    get_fbr_sale_type_name,
    get_hs_code_uoms,
    get_live_registration_type,
    map_uom,
    normalise_province,
    normalise_tax_id,
    parse_rate,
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

# FED in sales tax mode is reported as sales tax, not as FED payable.
FED_IN_SALES_TAX_MODE_SCENARIO_IDS = {"SN017", "SN018"}

# Sale types this app spells differently from the DI API specification.
SPEC_SALE_TYPES = {
    "SN016": "Processing/ Conversion of Goods",
    "SN024": "Goods as per SRO.297(|)/2023",
}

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


RETURN_POSTING_FIELD = "custom_fbr_return_posting"
RETURN_NOTE_TYPES = {
    "Post as Debit Note": "Debit Note",
    "Post as Credit Note": "Credit Note",
}


def is_adjustment_note(doc):
    return bool(cint(doc.get("is_return")) or cint(doc.get("is_debit_note")))


def get_note_type(doc):
    """FBR document type of a return or debit note, "" when it is not sent to FBR.

    Under rule 21 of the Sales Tax Rules a supplier's debit note raises the value of
    a supply. A return lowers it: a registered buyer documents that with their own
    debit note (rule 20), otherwise the supplier issues a credit note. DI API v1.12
    lists no credit note, so what to do with returns is up to the Company.
    """
    if cint(doc.get("is_debit_note")):
        return "Debit Note"
    if cint(doc.get("is_return")):
        from fbr_e_invoicing.utils import _get_company_fbr_field

        setting = _get_company_fbr_field(doc.company, RETURN_POSTING_FIELD)
        return RETURN_NOTE_TYPES.get(setting, "")
    return ""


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
    if is_adjustment_note(doc) and not get_note_type(doc):
        return _(
            "Returns are not sent to FBR for this Company (see Returns on its FBR tab)."
        )
    if is_adjustment_note(doc) and not get_original_fbr_invoice_number(doc):
        if not doc.get("return_against"):
            return _("A return or debit note needs the original invoice in Return Against.")
        return _(
            "The original invoice {0} has no FBR Invoice Number. Post it to FBR first."
        ).format(doc.return_against)
    if is_covered_by_advances(doc):
        return _(
            "The whole value was already reported on advance receipt invoices, so there is "
            "nothing left to send to FBR."
        )
    if advance := get_unreported_advance(doc):
        return _(
            "The advance receipt invoice {0} has no FBR Invoice Number. Post it to FBR first."
        ).format(advance)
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
    payload = build_invoice_data(doc, allow_remote)
    if fbr_mode == MODE_SANDBOX:
        payload["scenarioId"] = _get_sandbox_scenario(doc, payload["buyerRegistrationType"])
    return payload


def build_invoice_data(doc, allow_remote=False):
    """The invoice in FBR's terms, without what only the sandbox needs."""
    adjustment = is_adjustment_note(doc)
    item_taxes = get_item_taxes(doc)
    sales_tax_charged = has_sales_tax_row(doc)
    return {
        "invoiceType": (get_note_type(doc) or "Credit Note") if adjustment else "Sale Invoice",
        "invoiceDate": formatdate(doc.posting_date, "yyyy-mm-dd"),
        **_get_seller(doc),
        **_get_buyer(doc, allow_remote),
        "invoiceRefNo": get_original_fbr_invoice_number(doc) if adjustment else "",
        "items": [
            _build_item(doc, row, item_taxes[row.name], sales_tax_charged, allow_remote)
            for row in doc.items or []
            # Nothing is left to report of items that were fully paid in advance.
            if get_advance_share(row) < 1
        ],
    }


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
    row = _as_advance_of_item(row)
    # Only what advance receipt invoices have not covered yet.
    left = 1 - get_advance_share(row)
    sign = -1 if cint(doc.get("is_return")) else 1
    # Notes that only change the value have no quantity.
    value_only = is_adjustment_note(doc) and not flt(row.qty) and flt(row.amount)
    if flt(row.qty) * sign <= 0 and not value_only:
        raise frappe.ValidationError(
            _("Invalid quantity for item {0}: {1}").format(row.item_code, row.qty)
        )

    item = _get_item_fbr_details(row.item_code)
    sale_type = cstr(row.custom_sale_type).strip()
    scenario_id = get_scenario_id(sale_type)
    payload_sale_type = map_sale_type_for_payload(sale_type, scenario_id)
    amounts, rates = taxes["amounts"], taxes["rates"]
    template_rate = _first_item_tax_rate(row.item_tax_template)
    uom, quantity = _get_uom_and_quantity(doc, row, allow_remote)
    quantity = flt(quantity * left, 4)

    value = flt(abs(flt(row.base_net_amount)) * left, 2)
    retail_value = 0.0
    if payload_sale_type == THIRD_SCHEDULE_SALE_TYPE:
        retail_value = flt(
            flt(item.custom_fbr_retail_price) * abs(flt(row.stock_qty) or flt(row.qty)) * left, 2
        )

    sales_tax_buckets = [SALES_TAX]
    fed = amounts.get(FED, 0.0)
    if scenario_id in FED_IN_SALES_TAX_MODE_SCENARIO_IDS and fed:
        sales_tax_buckets.append(FED)
        fed = 0.0

    # FBR's wording of a rate that is not a plain percentage.
    special_rate = cstr(item.custom_fbr_rate).strip()
    if sales_tax_charged or FED in sales_tax_buckets:
        sales_tax = flt(sum(amounts.get(bucket, 0.0) for bucket in sales_tax_buckets), 2)
        # An "Actual" tax row carries no rate, the item's own template does.
        charged_rates = [rates[bucket] for bucket in sales_tax_buckets if bucket in rates]
        rate = sum(charged_rates) if charged_rates else template_rate
    else:
        rate = template_rate
        percent, per_unit = parse_rate(special_rate) or (rate, 0.0)
        sales_tax = flt((retail_value or value) * percent / 100.0 + per_unit * quantity, 2)

    further_tax = amounts.get(FURTHER_TAX, 0.0)
    extra_tax = amounts.get(EXTRA_TAX, 0.0)

    return {
        "hsCode": row.custom_hs_code or "",
        "productDescription": unescape(
            strip_html(cstr(row.description or row.item_name or row.item_code))
        ).strip(),
        "rate": "Exempt"
        if payload_sale_type.casefold() == EXEMPT_SALE_TYPE
        else special_rate or format_rate(rate),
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
            abs(flt(row.discount_amount) * flt(row.qty)) * left * (flt(doc.conversion_rate) or 1),
            2,
        ),
        "saleType": get_fbr_sale_type_name(payload_sale_type, doc.company, allow_remote),
        "sroItemSerialNo": cstr(item.custom_fbr_sro_item_serial_no).strip(),
    }


def _as_advance_of_item(row):
    """An advance receipt invoice bills "1" of a sum. FBR gets the item and the quantity
    that sum pays for, so that all invoices of a supply add up to what was delivered."""
    if not row.get("custom_fbr_advance_item"):
        return row
    sign = -1 if flt(row.qty) < 0 else 1
    quantity = abs(flt(row.custom_fbr_advance_qty)) * sign
    return frappe._dict(
        row.as_dict(),
        item_code=row.custom_fbr_advance_item,
        qty=quantity,
        stock_qty=quantity * (flt(row.conversion_factor) or 1),
        discount_amount=0,
    )


def _get_item_fbr_details(item_code):
    fields = [
        fieldname
        for fieldname in (
            "custom_fbr_retail_price",
            "custom_fbr_rate",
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

    return SPEC_SALE_TYPES.get(scenario_id, normalized_sale_type)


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
