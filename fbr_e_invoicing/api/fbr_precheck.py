"""Local checks on a payload, so mistakes surface before anything is sent to FBR.

Errors are things FBR rejects. Warnings depend on the case and never block.
"""

import re
from collections import defaultdict

from frappe import _
from frappe.utils import cstr, flt, fmt_money, formatdate, getdate

from fbr_e_invoicing.api.build_fbr_payload import get_scenario_id
from fbr_e_invoicing.api.fbr_provisions import get_finder, is_free_of_further_tax, is_in_force
from fbr_e_invoicing.api.fbr_reference import (
    BUYER_TAX_ID_LENGTHS,
    SELLER_TAX_ID_LENGTHS,
    parse_rate,
)
from fbr_e_invoicing.api.fbr_retail_price import is_offered

AMOUNT_TOLERANCE = 1.0
# PRAL's examples of these sale types name an SRO. Without it, FBR answers with the errors 0077 and 0078.
SCENARIOS_WITH_SRO = {
    "SN005", "SN006", "SN007", "SN012", "SN013", "SN015", "SN019", "SN020", "SN022", "SN023", "SN024",
    "SN025", "SN028",
}  # fmt: skip
# Section 3(1A) of the Sales Tax Act puts further tax on top of the rates of sections 3(1) and 3(2). Not
# for end consumers, nor for retail prices, the steel sector and others: SRO 648(I)/2013. It also names
# section 4, but zero-rated goods for somebody who is not registered are nearly always exports.
SCENARIOS_WITH_FURTHER_TAX = {"SN001", "SN002", "SN005", "SN024"}
COTTON_GINNERS, ELECTRICITY_OF_RETAILERS, PROCESSING = "SN009", "SN013", "SN016"
SERVICES, POTASSIUM_CHLORATE = "SN019", "SN022"
ISLAMABAD = "CAPITAL TERRITORY"
# HS Codes of iron and steel
STEEL_CHAPTER = "72"
# Section 3(9) of the Sales Tax Act: 5% up to this value in a month, 7.5% above
RETAILERS_LIMIT = 20000


def check_payload(payload, rows=(), at_till=False, exchange_rate=1):
    """(errors, warnings) of a payload. `rows` are those of its items on the invoice."""
    errors, warnings = [], []
    # ERPNext rounds taxes in the currency of the invoice: a cent is several rupees.
    tolerance = max(AMOUNT_TOLERANCE, 0.01 * flt(exchange_rate))
    registered = payload.get("buyerRegistrationType") == "Registered"

    for fieldname, label in (
        ("sellerBusinessName", _("Seller name")),
        ("sellerAddress", _("Seller address")),
        ("sellerProvince", _("Seller province")),
        ("buyerBusinessName", _("Buyer name")),
        ("buyerProvince", _("Buyer province")),
    ):
        if not cstr(payload.get(fieldname)).strip():
            errors.append(_("{0} is missing").format(label))
    if not cstr(payload.get("buyerAddress")).strip():
        errors.append(_("Buyer address is missing"))
    elif payload["buyerAddress"] == payload.get("buyerProvince") and not at_till:
        warnings.append(_("The customer has no address, so FBR gets the province instead"))

    seller_tax_id = cstr(payload.get("sellerNTNCNIC"))
    if len(seller_tax_id) not in SELLER_TAX_ID_LENGTHS:
        errors.append(_("Company Tax ID must be a 7 character NTN or 13 digit CNIC"))
    buyer_tax_id = cstr(payload.get("buyerNTNCNIC"))
    if (registered or buyer_tax_id) and len(buyer_tax_id) not in BUYER_TAX_ID_LENGTHS:
        errors.append(_("Customer Tax ID must be a 7 character NTN or 13 digit CNIC"))
    if seller_tax_id and seller_tax_id == buyer_tax_id:
        errors.append(_("FBR does not allow invoices to yourself: buyer and seller Tax ID match"))

    items = payload.get("items") or []
    if not items:
        errors.append(_("At least one item is required"))
    item_errors, item_warnings = defaultdict(list), defaultdict(list)
    for position, item in enumerate(items):
        row = rows[position] if rows else None
        number = row.idx if row else position + 1
        scenario = get_scenario_id(row.custom_sale_type) if row else cstr(payload.get("scenarioId"))
        for item_messages in (_check_item(item, tolerance), _check_sale_type(item, scenario, payload)):
            for messages, found in zip((item_errors, item_warnings), item_messages, strict=True):
                for message in found:
                    messages[message].append(number)
        if not (registered or at_till) and lacks_further_tax(item, scenario):
            item_warnings[_("Further Tax is usually charged to unregistered buyers")].append(number)
    return errors + _name_rows(item_errors), warnings + _name_rows(item_warnings)


def _name_rows(messages):
    """What is wrong with several rows is said once."""
    return [
        (_("Row {0}: {1}") if len(numbers) == 1 else _("Rows {0}: {1}")).format(
            ", ".join(cstr(number) for number in numbers), message
        )
        for message, numbers in messages.items()
    ]


def lacks_further_tax(item, scenario):
    """Whether an item for an unregistered buyer has no further tax, though it is usually due."""
    return (
        scenario in SCENARIOS_WITH_FURTHER_TAX
        and not flt(item.get("furtherTax"))
        and not is_free_of_further_tax(item.get("hsCode"))
    )


def needs_sro(scenario, province):
    """Whether FBR wants the SRO and its serial number. For services they are those of the law of Islamabad:
    each province taxes services with a law of its own."""
    return scenario in SCENARIOS_WITH_SRO and (scenario != SERVICES or province == ISLAMABAD)


def _check_sale_type(item, scenario, payload):
    """What FBR wants for this sale type, besides the right tax"""
    errors, warnings = [], []
    schedule_no, serial_no = item.get("sroScheduleNo"), item.get("sroItemSerialNo")
    if scenario == COTTON_GINNERS and payload.get("buyerRegistrationType") != "Registered":
        errors.append(
            _(
                "FBR accepts the Sale Type of cotton ginners only for registered buyers. Enter the NTN of "
                "the customer, or choose another Sale Type"
            )
        )
    if needs_sro(scenario, payload.get("sellerProvince")) and not (schedule_no and serial_no):
        warnings.append(
            _(
                "FBR usually wants SRO / Schedule No and SRO Item Serial No for this Sale Type. Choose them "
                "on the Item with FBR > Rate and SRO, or enter them in the row"
            )
        )
    elif warning := describe_end(schedule_no, serial_no, payload.get("invoiceDate")):
        warnings.append(warning)
    if (
        scenario == ELECTRICITY_OF_RETAILERS
        and item.get("rate") == "5%"
        and flt(item.get("valueSalesExcludingST")) > RETAILERS_LIMIT
    ):
        warnings.append(
            _("Above {0} FBR refuses 5% for the electricity of retailers. The rate is 7.5%").format(
                fmt_money(RETAILERS_LIMIT)
            )
        )
    if scenario == PROCESSING and cstr(item.get("hsCode")).startswith(STEEL_CHAPTER):
        warnings.append(_("FBR wants the Sale Type Toll Manufacturing from the steel sector"))
    if scenario == POTASSIUM_CHLORATE and item.get("uoM") != "KG":
        warnings.append(_("FBR wants the quantity of potassium chlorate in KG"))
    return errors, warnings


def describe_end(schedule_no, serial_no, date=None):
    """What to know about an SRO that does not apply on this date. Rates often end after a year, and FBR's
    error does not say so."""
    provision = schedule_no and get_finder().find(schedule_no, serial_no)
    if not provision or is_in_force(provision, date):
        return ""
    if provision.valid_until and getdate(provision.valid_until) < getdate(date):
        text, day = (
            _("{0} ended on {1}. FBR > Find Sale Type on the Item shows what applies now"),
            "valid_until",
        )
    else:
        text, day = (
            _("{0} only applies from {1} on. FBR > Find Sale Type shows what applies now"),
            "valid_from",
        )
    return text.format(provision.name, formatdate(provision[day]))


def _check_item(item, tolerance):
    errors, warnings = [], []
    value = flt(item.get("valueSalesExcludingST"))
    sale_type = cstr(item.get("saleType")).casefold()
    sales_tax = flt(item.get("salesTaxApplicable"))
    retail_value = flt(item.get("fixedNotifiedValueOrRetailPrice"))
    third_schedule = "3rd schedule" in sale_type

    if not re.fullmatch(r"\d{4}\.\d{4}", cstr(item.get("hsCode"))):
        errors.append(_("HS Code must look like 0000.0000, got '{0}'").format(item.get("hsCode") or ""))
    if not item.get("uoM"):
        errors.append(_("UOM is missing"))
    if value < 0:
        errors.append(
            _("The discount is higher than the price without sales tax, which is due on the retail price")
            if third_schedule
            else _("The value is negative. Enter a discount as a discount, not as an item")
        )
    elif not value:
        errors.append(
            _(
                "FBR accepts no items without a value. 3rd Schedule goods are taxed even if they are "
                "free: charge a small price for them, in a Pricing Rule as its Free Item Rate"
            )
            if third_schedule
            else _("FBR accepts no items without a value")
        )
    if third_schedule and not retail_value:
        errors.append(_("3rd Schedule goods need an FBR Retail Price on the Item"))

    if item.get("rate") == "Exempt":
        if sales_tax:
            errors.append(_("Exempt goods cannot carry sales tax"))
    elif (
        value >= 0
        and not (third_schedule and not retail_value)
        and (rate_parts := parse_rate(item.get("rate")))
    ):
        rate, per_unit = rate_parts
        base = retail_value if third_schedule else value
        fed = flt(item.get("fedPayable"))
        if fed and not third_schedule and abs((value + fed) * rate / 100.0 - sales_tax) <= tolerance:
            # The value of a supply includes excise duty, section 2(46) of the Sales Tax Act.
            base = value + fed
            warnings.append(
                _(
                    "Sales tax is charged on the value with FED. Use Validate with FBR to see whether it is accepted"
                )
            )
        expected = base * rate / 100.0 + per_unit * flt(item.get("quantity"))
        if per_unit and abs(expected - sales_tax) > tolerance:
            # Only a hint: the rate's unit may differ from the unit sold.
            warnings.append(
                _("Sales tax charged is {0}, but {1} comes to {2} for {3} {4}").format(
                    fmt_money(sales_tax),
                    item.get("rate"),
                    fmt_money(expected),
                    item.get("quantity"),
                    item.get("uoM"),
                )
            )
        elif abs(expected - sales_tax) > tolerance:
            message = _("Sales tax charged is {0}, but {1} of {2} is {3}").format(
                fmt_money(sales_tax), item.get("rate"), fmt_money(base), fmt_money(expected)
            )
            if third_schedule:
                message += ". " + (
                    _("3rd Schedule goods are taxed on the retail price: set the Type to On Retail Price")
                    if is_offered()
                    else _(
                        "3rd Schedule goods are taxed on the retail price: charge the tax as an Actual "
                        "amount in the taxes table, or update ERPNext to version 16.33"
                    )
                )
            errors.append(message)
        if "zero-rate" in sale_type and rate:
            errors.append(_("Zero-rated goods must have a 0% rate"))
    return errors, warnings
