from collections import defaultdict
from html import unescape

import frappe
from frappe import _
from frappe.utils import cint, cstr, flt, formatdate, strip_html

from fbr_e_invoicing.api.fbr_advance import (
    get_advance_share,
    get_unreported_advance,
    is_covered_by_advances,
)
from fbr_e_invoicing.api.fbr_correction import get_original_at_fbr
from fbr_e_invoicing.api.fbr_reference import (
    get_buyer_identity,
    get_fbr_sale_type_name,
    get_hs_code_uoms,
    get_live_registration_type,
    map_uom,
    normalise_province,
    normalise_tax_id,
    parse_rate,
)
from fbr_e_invoicing.api.fbr_retail_price import get_retail_value, get_row_price, is_third_schedule
from fbr_e_invoicing.api.fbr_status import (
    NO_VALUE,
    PAID_IN_ADVANCE,
    SUPPORTED_DOCTYPES,
    get_invoice,
    get_invoice_number,
    is_opening_invoice,
)
from fbr_e_invoicing.api.fbr_tax import (
    EXTRA_TAX,
    FED,
    FURTHER_TAX,
    SALES_TAX,
    SALES_TAX_WITHHELD,
    get_item_taxes,
    get_template_rates,
    has_sales_tax_row,
)
from fbr_e_invoicing.utils import get_company_field, get_mode, is_production

# ============================================================
# SALE TYPES
# ============================================================

STANDARD_RATE_SALE_TYPE = "Goods at standard rate (default)"
REDUCED_RATE_SALE_TYPE = "Goods at Reduced Rate"
THIRD_SCHEDULE_SALE_TYPE = "3rd Schedule Goods"
EXEMPT_SALE_TYPE = "exempt goods"

# What FBR calls the sale types that this app splits up by test scenario, or spells differently.
SALE_TYPES_AT_FBR = {
    "SN001": STANDARD_RATE_SALE_TYPE,
    "SN002": STANDARD_RATE_SALE_TYPE,
    "SN005": REDUCED_RATE_SALE_TYPE,
    "SN008": THIRD_SCHEDULE_SALE_TYPE,
    "SN016": "Processing/ Conversion of Goods",
    "SN024": "Goods as per SRO.297(|)/2023",
    "SN026": STANDARD_RATE_SALE_TYPE,
    "SN027": THIRD_SCHEDULE_SALE_TYPE,
    "SN028": REDUCED_RATE_SALE_TYPE,
}

STANDARD_RATE_SCENARIO_IDS = {"SN001", "SN002", "SN026"}
# Exempt and zero-rated goods have no sales tax that could be missing.
SCENARIOS_WITHOUT_TAX = {"SN006", "SN007"}
# FED in sales tax mode is reported as sales tax, not as FED payable.
FED_IN_SALES_TAX_MODE_SCENARIO_IDS = {"SN017", "SN018"}

# The amounts of an item, which add up when free ones are reported as part of it.
AMOUNT_FIELDS = (
    "totalValues",
    "valueSalesExcludingST",
    "fixedNotifiedValueOrRetailPrice",
    "salesTaxApplicable",
    "salesTaxWithheldAtSource",
    "extraTax",
    "furtherTax",
    "fedPayable",
    "discount",
)


# ============================================================
# ENTRY POINTS
# ============================================================


@frappe.whitelist()
def get_payload_preview(doctype: str, docname: str):
    """What would be sent to FBR. Nothing is sent."""
    if doctype not in SUPPORTED_DOCTYPES:
        frappe.throw(_("Unsupported document type for FBR: {0}").format(doctype))
    frappe.has_permission(doctype, "read", doc=docname, throw=True)
    return build_invoice_payload(frappe.get_doc(doctype, docname))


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
        setting = get_company_field(doc.company, RETURN_POSTING_FIELD)
        return RETURN_NOTE_TYPES.get(setting, "")
    return ""


def get_original_fbr_invoice_number(doc):
    if not doc.get("return_against"):
        return ""
    return get_invoice_number(get_invoice(doc.doctype, doc.return_against) or {})


def get_invoice_waited_for(doc):
    """An invoice that FBR has to get before this one, and that is still in the queue."""
    candidates = []
    if is_adjustment_note(doc) and doc.get("return_against") and not get_original_fbr_invoice_number(doc):
        candidates.append((doc.doctype, doc.return_against))
    if advance := get_unreported_advance(doc):
        candidates.append(("Sales Invoice", advance))
    for doctype, name in candidates:
        if frappe.db.exists("FBR Queue", {"document_type": doctype, "document_name": name}):
            return name
    return None


def get_not_reportable_reason(doc):
    """Why an otherwise fine invoice cannot be reported to FBR (yet). "" when it can."""
    if cint(doc.get("is_consolidated")):
        return _("This invoice consolidates POS Invoices that are reported to FBR individually.")
    if is_opening_invoice(doc):
        return _("Opening invoices are not reported to FBR. They only bring a balance into ERPNext.")
    if is_adjustment_note(doc) and not get_note_type(doc):
        return _("Returns are not sent to FBR for this Company (see Returns on its FBR tab).")
    without_value = get_status_without_value(doc)
    if without_value == PAID_IN_ADVANCE:
        return _(
            "The whole value was already reported on advance receipt invoices, so there is "
            "nothing left to send to FBR."
        )
    if without_value:
        return _("Nothing on this invoice has a value, so there is nothing to send to FBR.")
    if original := get_original_at_fbr(doc):
        return _(
            "FBR still has {0}, which this invoice replaces. Cancel or edit that one in FBR's portal "
            "and use FBR > Record FBR Correction on it, so that the sale is not reported twice."
        ).format(original)
    if is_adjustment_note(doc) and not get_original_fbr_invoice_number(doc):
        if not doc.get("return_against"):
            return _("A return or debit note needs the original invoice in Return Against.")
        if get_invoice_waited_for(doc):
            return ""
        return _("The original invoice {0} has no FBR Invoice Number. Post it to FBR first.").format(
            doc.return_against
        )
    if get_invoice_waited_for(doc):
        return ""
    if advance := get_unreported_advance(doc):
        return _("The advance receipt invoice {0} has no FBR Invoice Number. Post it to FBR first.").format(
            advance
        )
    return ""


# ============================================================
# WHICH ROWS FBR GETS
# ============================================================


def get_reported_rows(doc):
    """[(row, [free rows])] in the order of the items FBR gets.

    FBR refuses items without a value. What is given away with more of the same is reported as
    part of it. Rows that were paid in advance are on the advance receipt invoices already.
    """
    return _sort_rows(doc)[0]


def get_free_rows_left_out(doc):
    """What is given away with something else. Only the printed invoice shows it."""
    return _sort_rows(doc)[1]


def get_status_without_value(doc):
    """The status of an invoice on which nothing is left that FBR would accept, else ""."""
    if is_covered_by_advances(doc):
        return PAID_IN_ADVANCE
    return NO_VALUE if doc.get("items") and not get_reported_rows(doc) else ""


def _sort_rows(doc):
    rows = [row for row in doc.items or [] if get_advance_share(row) < 1]
    paid_items = {row.item_code for row in rows if row.item_code and not _is_free(row)}
    reported, free_rows, left_out = [], defaultdict(list), []
    for row in rows:
        if not _is_free(row):
            reported.append((row, []))
        elif row.item_code in paid_items:
            free_rows[row.item_code].append(row)
        elif is_third_schedule(row.get("custom_sale_type")) and not cint(doc.get("is_return")):
            # Taxed on the retail price, whatever the customer pays. So this needs a price.
            reported.append((row, []))
        else:
            left_out.append(row)
    for row, free in reported:
        free.extend(free_rows.pop(row.item_code, []))
    return reported, left_out


def _is_free(row):
    # ERPNext may add what is lost in rounding to the last row, even if that is free.
    return bool(flt(row.qty)) and not (flt(row.amount) and flt(row.base_net_amount))


# ============================================================
# SELLER AND BUYER
# ============================================================


def get_seller(company, province, address=None):
    details = (
        frappe.db.get_value("Company", company, ["company_name", "tax_id"], as_dict=True) or frappe._dict()
    )
    return {
        "sellerNTNCNIC": normalise_tax_id(details.tax_id),
        "sellerBusinessName": details.company_name or company or "",
        "sellerProvince": normalise_province(province),
        "sellerAddress": get_address_text("Company", company, address),
    }


def get_buyer_province(doc):
    """Invoices from before version 1.8 only have it in their Tax Category."""
    return (
        normalise_province(doc.get("custom_fbr_buyer_province"))
        or normalise_province(doc.get("tax_category"))
        or normalise_province(get_customer_province(doc))
    )


def get_customer_province(doc):
    return doc.get("customer") and frappe.db.get_value("Customer", doc.customer, "custom_province")


def _get_buyer(doc, allow_remote=False):
    fields = ["customer_name", "tax_id"]
    for fieldname in ("ntn", "nic", "custom_fbr_registration_type"):
        if frappe.db.has_column("Customer", fieldname):
            fields.append(fieldname)
    customer = (
        frappe.db.get_value("Customer", doc.customer, fields, as_dict=True) if doc.customer else None
    ) or frappe._dict()

    tax_id, registration = get_buyer_identity(customer)
    if allow_remote:
        registration = get_live_registration_type(tax_id, doc.company) or registration
    address = get_address_text("Customer", doc.customer, doc.get("customer_address"))
    if not address and (allow_remote or registration != "Registered"):
        # FBR wants an address of every buyer, and nobody asks for it at a till. The check before
        # may not have known yet that this one is registered.
        address = get_buyer_province(doc)

    return {
        "buyerNTNCNIC": tax_id,
        "buyerBusinessName": customer.customer_name or doc.customer_name or "",
        "buyerProvince": get_buyer_province(doc),
        "buyerAddress": address,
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

    if not get_mode(doc.company):
        frappe.throw(_("On the FBR tab of Company {0}, choose the Mode.").format(doc.company))
    payload = build_invoice_data(doc, allow_remote)
    if not is_production(doc.company):
        payload["scenarioId"] = _get_sandbox_scenario(
            get_reported_rows(doc), payload["buyerRegistrationType"]
        )
    return payload


def build_invoice_data(doc, allow_remote=False):
    """The invoice in FBR's terms, without what only the sandbox needs."""
    adjustment = is_adjustment_note(doc)
    item_taxes = get_item_taxes(doc)
    sales_tax_charged = has_sales_tax_row(doc)

    def build(row, paid_row):
        return _build_item(doc, row, paid_row, item_taxes[row.name], sales_tax_charged, allow_remote)

    return {
        "invoiceType": (get_note_type(doc) or "Credit Note") if adjustment else "Sale Invoice",
        "invoiceDate": formatdate(doc.posting_date, "yyyy-mm-dd"),
        **get_seller(doc.company, doc.get("custom_province"), doc.get("company_address")),
        **_get_buyer(doc, allow_remote),
        "invoiceRefNo": get_original_fbr_invoice_number(doc) if adjustment else "",
        "items": [
            _add_free_items(build(row, row), [build(free_row, row) for free_row in free_rows])
            for row, free_rows in get_reported_rows(doc)
        ],
    }


def _add_free_items(item, free_items):
    for free_item in free_items:
        if free_item["uoM"] == item["uoM"]:
            item["quantity"] = flt(item["quantity"] + free_item["quantity"], 4)
        for fieldname in AMOUNT_FIELDS:
            total = flt(flt(item[fieldname]) + flt(free_item[fieldname]), 2)
            item[fieldname] = total or item[fieldname]
    return item


def _get_sandbox_scenario(rows, registration_type):
    sale_type = cstr(rows[0][0].custom_sale_type) if rows else ""
    scenario_id = get_scenario_id(sale_type)
    if not scenario_id:
        raise frappe.ValidationError(
            _(
                "FBR's test system has no test case for the Sale Type {0}. Choose another one for the test."
            ).format(sale_type)
            if sale_type
            else _("Choose a Sale Type for the item. FBR's test system needs its test case.")
        )
    if scenario_id in ("SN001", "SN002"):
        return "SN001" if registration_type == "Registered" else "SN002"
    return scenario_id


def _build_item(doc, row, paid_row, taxes, sales_tax_charged, allow_remote):
    row = _as_advance_of_item(row)
    # Only what advance receipt invoices have not covered yet.
    left = 1 - get_advance_share(row)
    sign = -1 if cint(doc.get("is_return")) else 1
    # Notes that only change the value have no quantity.
    value_only = is_adjustment_note(doc) and not flt(row.qty) and flt(row.amount)
    if flt(row.qty) * sign <= 0 and not value_only:
        raise frappe.ValidationError(_("Invalid quantity for item {0}: {1}").format(row.item_code, row.qty))

    special = get_rate_details(row)
    sale_type = cstr(row.custom_sale_type).strip()
    scenario_id = get_scenario_id(sale_type)
    payload_sale_type = map_sale_type_for_payload(sale_type, scenario_id)
    amounts, rates = taxes["amounts"], taxes["rates"]
    uom, quantity = _get_uom_and_quantity(doc, row, allow_remote)
    quantity = flt(quantity * left, 4)

    # Negative if the row takes something off the invoice. FBR has no place for that.
    value = flt(flt(row.base_net_amount) * sign * left, 2)
    # 0 for everything but 3rd Schedule goods.
    retail_value = flt(abs(get_retail_value(row, get_row_price(row))) * left, 2)

    sales_tax_buckets = [SALES_TAX]
    fed = amounts.get(FED, 0.0)
    if scenario_id in FED_IN_SALES_TAX_MODE_SCENARIO_IDS and fed:
        sales_tax_buckets.append(FED)
        fed = 0.0
    template_rates = get_template_rates(row.item_tax_template)
    template_rate = sum(template_rates[bucket] for bucket in sales_tax_buckets)

    # FBR's wording of a rate that is not a plain percentage.
    special_rate = special["custom_fbr_rate"]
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
        "productDescription": get_item_description(row),
        "rate": "Exempt"
        if payload_sale_type.casefold() == EXEMPT_SALE_TYPE
        else special_rate or format_rate(rate),
        "uoM": uom,
        "quantity": quantity,
        "totalValues": flt(value + sales_tax + further_tax + extra_tax + fed, 2),
        "valueSalesExcludingST": value,
        "fixedNotifiedValueOrRetailPrice": retail_value,
        "salesTaxApplicable": sales_tax,
        # FBR accepts either zero or the full sales tax here (error 0008). A part cannot be told.
        "salesTaxWithheldAtSource": sales_tax
        if sales_tax and abs(amounts.get(SALES_TAX_WITHHELD, 0.0) - sales_tax) <= 1
        else 0.0,
        # FBR expects this to be empty, not zero, when it does not apply.
        "extraTax": extra_tax or "",
        "furtherTax": further_tax,
        "sroScheduleNo": special["custom_fbr_sro_schedule_no"],
        "fedPayable": fed,
        "discount": flt(_get_discount(doc, row, paid_row) * left, 2),
        "saleType": get_fbr_sale_type_name(payload_sale_type, doc.company, allow_remote),
        "sroItemSerialNo": special["custom_fbr_sro_item_serial_no"],
    }


def get_item_description(row):
    return unescape(strip_html(cstr(row.description or row.item_name or row.item_code))).strip()


def _get_discount(doc, row, paid_row):
    """The discount on the item and its share of a discount on the whole invoice. Like the
    value it was deducted from, it does not include the sales tax."""
    # ERPNext 16.0 has a negative "discount" on items sold above their list price.
    on_item = max(flt(row.discount_amount), 0) * abs(flt(row.qty))
    if flt(paid_row.amount):
        # Prices may include the sales tax. That cannot be seen on an item that is free.
        net_amount = flt(paid_row.net_amount) + flt(paid_row.get("distributed_discount_amount"))
        on_item *= net_amount / flt(paid_row.amount)
    sign = -1 if cint(doc.get("is_return")) else 1
    on_invoice = max(flt(row.get("distributed_discount_amount")) * sign, 0)
    return (on_item + on_invoice) * (flt(doc.conversion_rate) or 1)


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


RATE_FIELDS = ("custom_fbr_rate", "custom_fbr_sro_schedule_no", "custom_fbr_sro_item_serial_no")


def get_rate_details(row):
    """{field: text}: the rate in FBR's own words, the SRO and its serial number. What the row has goes
    before what the Item has: the same goods are sold at a reduced rate to some buyers only."""
    details = {fieldname: cstr(row.get(fieldname)).strip() for fieldname in RATE_FIELDS}
    if any(details.values()) or not row.item_code:
        return details
    item = frappe.get_cached_value("Item", row.item_code, [*RATE_FIELDS, "custom_sale_type"], as_dict=True)
    if not item or (
        # The SRO of an item that usually has another rate does not belong to a sale at the standard rate.
        item.custom_sale_type
        and get_scenario_id(row.custom_sale_type) in STANDARD_RATE_SCENARIO_IDS
        and get_scenario_id(item.custom_sale_type) not in STANDARD_RATE_SCENARIO_IDS
    ):
        return details
    return {fieldname: cstr(item[fieldname]).strip() for fieldname in RATE_FIELDS}


def _get_uom_and_quantity(doc, row, allow_remote):
    """Stock UOM with stock quantity. If it does not suit the HS Code, the selling UOM or another
    one that the item can be converted to."""
    stock = (
        map_uom(row.stock_uom or row.uom),
        flt(abs(flt(row.stock_qty) or flt(row.qty)), 4),
    )
    selling = (map_uom(row.uom or row.stock_uom), flt(abs(flt(row.qty)), 4))

    allowed = {uom.casefold() for uom in get_hs_code_uoms(row.custom_hs_code, doc.company, allow_remote)}
    if not allowed or stock[0].casefold() in allowed:
        return stock
    if selling[0].casefold() in allowed:
        return selling
    for other in frappe.get_all(
        "UOM Conversion Detail",
        filters={"parenttype": "Item", "parent": row.item_code or "", "conversion_factor": [">", 0]},
        fields=["uom", "conversion_factor"],
        order_by="idx",
    ):
        if map_uom(other.uom).casefold() in allowed:
            return map_uom(other.uom), flt(stock[1] / other.conversion_factor, 4)
    return stock


# ============================================================
# RATE AND SALE TYPE
# ============================================================


def format_rate(rate):
    rate = flt(rate, 4)
    return f"{int(rate) if rate.is_integer() else rate}%"


def get_in_sales_tax_mode(sale_type, fed):
    """The part of the excise duty that is collected as if it was sales tax: all of it for some sales,
    section 7 of the Federal Excise Act, and nothing otherwise."""
    return flt(fed) if fed and get_scenario_id(sale_type) in FED_IN_SALES_TAX_MODE_SCENARIO_IDS else 0.0


def get_scenario_id(sale_type):
    sale_type = cstr(sale_type).strip()
    return cstr(sale_type and frappe.get_cached_value("FBR Sale Type", sale_type, "scenario_id"))


def map_sale_type_for_payload(sale_type, scenario_id):
    return SALE_TYPES_AT_FBR.get(scenario_id, cstr(sale_type).strip())


def get_name_at_fbr(sale_type):
    """What FBR calls a sale type of this app."""
    return map_sale_type_for_payload(sale_type, get_scenario_id(sale_type))


# ============================================================
# ADDRESSES
# ============================================================


def get_address_text(link_doctype, link_name, address_name=None):
    return get_address(link_doctype, link_name, address_name).text


def get_address(link_doctype, link_name, address_name=None):
    """The address chosen on the invoice, else the primary or latest one of the party.

    With its text and phone, which are empty if there is no address.
    """
    filters = {"name": address_name}
    if not address_name:
        names = link_name and frappe.get_all(
            "Dynamic Link",
            filters={"parenttype": "Address", "link_doctype": link_doctype, "link_name": link_name},
            pluck="parent",
        )
        if not names:
            return frappe._dict(text="", phone="")
        filters = {"name": ["in", names], "disabled": 0}
    parts = ["address_line1", "address_line2", "city", "state", "pincode"]
    addresses = frappe.get_all(
        "Address",
        filters=filters,
        fields=[*parts, "phone"],
        order_by="is_primary_address desc, creation desc",
        limit=1,
    )
    return frappe._dict(
        text=", ".join(address[part] for address in addresses for part in parts if address[part]),
        phone="".join(cstr(address.phone) for address in addresses),
    )
