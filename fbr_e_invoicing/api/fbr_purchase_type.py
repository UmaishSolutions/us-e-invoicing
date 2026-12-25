"""What kind of purchase a line of a supplier's invoice is. Annex-A of the sales tax return asks for it in
the words of FBR's own list, with the SRO and its serial number, just as the supplier has reported the sale.

Whoever enters the invoice can choose it in the row. Most leave it to the app: goods are bought under the same
part of the law as they are sold, unless the tax on the invoice says otherwise.
"""

import frappe
from frappe.utils import cstr, flt

from fbr_e_invoicing.api.build_fbr_payload import (
    EXEMPT_SALE_TYPE,
    RATE_FIELDS,
    REDUCED_RATE_SALE_TYPE,
    SCENARIOS_WITHOUT_TAX,
    STANDARD_RATE_SALE_TYPE,
    THIRD_SCHEDULE_SALE_TYPE,
    format_rate,
    get_name_at_fbr,
    get_scenario_id,
)
from fbr_e_invoicing.api.fbr_reference import parse_rate

TYPE_FIELD = "custom_fbr_purchase_type"
SRO_FIELDS = ("custom_fbr_sro_schedule_no", "custom_fbr_sro_item_serial_no")
STANDARD_RATE = 18
# SRO 297(I)/2023
LUXURY_RATE, LUXURY_SALE_TYPE = 25, "Goods as per SRO.297(|)/2023"
SERVICES = "Services"
# Suppliers round, and ERPNext does it once more.
TOLERANCE = 0.25


def get_purchase_type(row):
    """What a row of `fbr_purchase.get_purchased_items` is: `name` at FBR, `sale_type` in this app if it has
    one, the `rate` in FBR's words, `sro_schedule_no` and `sro_item_serial_no`."""
    item = _get_item(row.item_code)
    percent = _get_percent(row)
    if chosen := cstr(row.get(TYPE_FIELD)):
        sale_type, name = chosen, get_name_at_fbr(chosen)
    elif item.custom_sale_type and _fits(item.custom_sale_type, percent):
        sale_type, name = item.custom_sale_type, get_name_at_fbr(item.custom_sale_type)
    else:
        sale_type, name = "", _get_name_by_tax(row, percent)

    details = [cstr(row.get(fieldname)) for fieldname in SRO_FIELDS]
    is_of_item = bool(name) and name == get_name_at_fbr(item.custom_sale_type)
    if is_of_item and not any(details):
        details = [cstr(item[fieldname]) for fieldname in SRO_FIELDS]
    schedule, serial = details
    return frappe._dict(
        name=name,
        sale_type=sale_type,
        rate=_get_rate(row, name, percent, cstr(item.custom_fbr_rate) if is_of_item else ""),
        sro_schedule_no=schedule,
        sro_item_serial_no=serial,
    )


def _get_item(item_code):
    fields = ["custom_sale_type", *RATE_FIELDS]
    return (
        item_code and frappe.get_cached_value("Item", item_code, fields, as_dict=True)
    ) or frappe._dict.fromkeys(fields, "")


def _get_percent(row):
    """The rate of the tax. It is worked out if the tax was entered as an amount."""
    if flt(row.rate):
        return flt(row.rate)
    value, tax = flt(row.base_net_amount), flt(row.sales_tax) or flt(row.service_tax)
    return flt(100 * tax / value, 1) if value else 0.0


def _is(percent, rate):
    return abs(percent - rate) <= TOLERANCE


def _fits(sale_type, percent):
    """Whether a supplier can have charged this for such goods. No tax at all fits everything."""
    if not percent:
        return True
    if get_scenario_id(sale_type) in SCENARIOS_WITHOUT_TAX:
        return False
    name = get_name_at_fbr(sale_type)
    if name == STANDARD_RATE_SALE_TYPE:
        return _is(percent, STANDARD_RATE)
    return name != REDUCED_RATE_SALE_TYPE or percent < STANDARD_RATE - TOLERANCE


def _get_name_by_tax(row, percent):
    """Without tax nobody can tell: the goods may be exempt, or the supplier not registered."""
    if flt(row.service_tax) and not flt(row.sales_tax):
        return SERVICES
    if not percent:
        return ""
    if _is(percent, STANDARD_RATE):
        return STANDARD_RATE_SALE_TYPE
    if _is(percent, LUXURY_RATE):
        return LUXURY_SALE_TYPE
    return REDUCED_RATE_SALE_TYPE if percent < STANDARD_RATE else ""


def _get_rate(row, name, percent, usual_rate):
    if name.casefold() == EXEMPT_SALE_TYPE and not percent:
        return "Exempt"
    if percent and name == THIRD_SCHEDULE_SALE_TYPE and not flt(row.rate):
        # An amount that is a percentage of the retail price, not of the value.
        return format_rate(STANDARD_RATE)
    _percent, per_unit = parse_rate(usual_rate) or (0, 0)
    return usual_rate if percent and per_unit else format_rate(percent)
