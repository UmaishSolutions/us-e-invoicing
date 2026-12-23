"""Local checks on a payload, so mistakes surface before anything is sent to FBR.

Errors are things FBR rejects. Warnings depend on the case and never block.
"""

import re

from frappe import _
from frappe.utils import cstr, flt

from fbr_e_invoicing.api.fbr_reference import (
    BUYER_TAX_ID_LENGTHS,
    SELLER_TAX_ID_LENGTHS,
    parse_rate,
)

AMOUNT_TOLERANCE = 1.0


def check_payload(payload):
    errors, warnings = [], []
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
        message = _("Buyer address is missing")
        (errors if registered else warnings).append(message)

    seller_tax_id = cstr(payload.get("sellerNTNCNIC"))
    if len(seller_tax_id) not in SELLER_TAX_ID_LENGTHS:
        errors.append(_("Company Tax ID must be a 7 character NTN or 13 digit CNIC"))
    buyer_tax_id = cstr(payload.get("buyerNTNCNIC"))
    if (registered or buyer_tax_id) and len(buyer_tax_id) not in BUYER_TAX_ID_LENGTHS:
        errors.append(_("Customer Tax ID must be a 7 character NTN or 13 digit CNIC"))
    if seller_tax_id and seller_tax_id == buyer_tax_id:
        errors.append(_("FBR does not allow invoices to yourself: buyer and seller Tax ID match"))

    if not payload.get("items"):
        errors.append(_("At least one item is required"))
    for idx, item in enumerate(payload.get("items") or [], 1):
        item_errors, item_warnings = _check_item(item, registered)
        errors.extend(_("Row {0}: {1}").format(idx, message) for message in item_errors)
        warnings.extend(_("Row {0}: {1}").format(idx, message) for message in item_warnings)
    return errors, warnings


def _check_item(item, registered):
    errors, warnings = [], []
    sale_type = cstr(item.get("saleType")).casefold()
    sales_tax = flt(item.get("salesTaxApplicable"))
    retail_value = flt(item.get("fixedNotifiedValueOrRetailPrice"))
    third_schedule = "3rd schedule" in sale_type

    if not re.fullmatch(r"\d{4}\.\d{4}", cstr(item.get("hsCode"))):
        errors.append(_("HS Code must look like 0000.0000, got '{0}'").format(item.get("hsCode") or ""))
    if not item.get("uoM"):
        errors.append(_("UOM is missing"))
    if third_schedule and not retail_value:
        errors.append(_("3rd Schedule goods need an FBR Retail Price on the Item"))

    if item.get("rate") == "Exempt":
        if sales_tax:
            errors.append(_("Exempt goods cannot carry sales tax"))
    elif not (third_schedule and not retail_value) and (rate_parts := parse_rate(item.get("rate"))):
        rate, per_unit = rate_parts
        base = retail_value if third_schedule else flt(item.get("valueSalesExcludingST"))
        expected = base * rate / 100.0 + per_unit * flt(item.get("quantity"))
        if per_unit and abs(expected - sales_tax) > AMOUNT_TOLERANCE:
            # Only a hint: the rate's unit may differ from the unit sold.
            warnings.append(
                _("Sales tax charged is {0}, but {1} comes to {2} for {3} {4}").format(
                    flt(sales_tax, 2),
                    item.get("rate"),
                    flt(expected, 2),
                    item.get("quantity"),
                    item.get("uoM"),
                )
            )
        elif abs(expected - sales_tax) > AMOUNT_TOLERANCE:
            message = _("Sales tax charged is {0}, but {1} of {2} is {3}").format(
                flt(sales_tax, 2), item.get("rate"), flt(base, 2), flt(expected, 2)
            )
            if third_schedule:
                message += ". " + _(
                    "3rd Schedule goods are taxed on the retail price: charge the tax as "
                    "an Actual amount in the taxes table"
                )
            errors.append(message)
        if "zero-rate" in sale_type and rate:
            errors.append(_("Zero-rated goods must have a 0% rate"))

    if ("reduced rate" in sale_type or "exempt" in sale_type) and not (
        item.get("sroScheduleNo") and item.get("sroItemSerialNo")
    ):
        warnings.append(
            _("Reduced rate and exempt goods usually need the SRO details on the Item")
        )
    if not registered and "standard rate" in sale_type and not flt(item.get("furtherTax")):
        warnings.append(_("Further Tax is usually charged to unregistered buyers"))
    return errors, warnings
