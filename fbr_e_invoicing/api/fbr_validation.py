"""Checks before an invoice is submitted, so that FBR does not have to reject it."""

import frappe
from frappe import _
from frappe.model import child_table_fields, default_fields
from frappe.utils import (
    add_days,
    add_months,
    cint,
    flt,
    fmt_money,
    formatdate,
    get_last_day,
    getdate,
    now_datetime,
    nowdate,
)

from fbr_e_invoicing.api.build_fbr_payload import (
    SCENARIOS_WITHOUT_TAX,
    build_invoice_payload,
    get_buyer_province,
    get_customer_province,
    get_free_rows_left_out,
    get_not_reportable_reason,
    get_note_type,
    get_rate_details,
    get_reported_rows,
    get_scenario_id,
    get_status_without_value,
    is_adjustment_note,
)
from fbr_e_invoicing.api.fbr_precheck import check_payload, lacks_further_tax
from fbr_e_invoicing.api.fbr_reference import normalise_province
from fbr_e_invoicing.api.fbr_retail_price import FIELD as RETAIL_PRICE_FIELD
from fbr_e_invoicing.api.fbr_retail_price import get_row_price
from fbr_e_invoicing.api.fbr_status import (
    SUPPORTED_DOCTYPES,
    is_opening_invoice,
    is_reported,
    is_till_sale,
)
from fbr_e_invoicing.api.fbr_tax import (
    FED,
    FURTHER_TAX,
    POS_FEE,
    SALES_TAX,
    SALES_TAX_WITHHELD,
    classify_output_tax,
    classify_tax_account,
    get_charged_taxes,
    get_item_taxes,
    get_template_rates,
    has_sales_tax_row,
)
from fbr_e_invoicing.api.fbr_taxpayer import INACTIVE, NOT_REGISTERED, STATUS_FIELD
from fbr_e_invoicing.fbr_e_invoicing.doctype.fbr_outlet.fbr_outlet import get_outlet
from fbr_e_invoicing.pakistan_tax_setup import get_or_create_account
from fbr_e_invoicing.utils import get_company_field, get_configuration_error, is_fbr_enabled

# Section 3(1A) of the Sales Tax Act, in percent
FURTHER_TAX_RATE = 4
# SRO 1006(I)/2021
POS_FEE_AMOUNT = 1
# Rule 22(4) of the Sales Tax Rules, DI API error 0034
NOTE_WINDOW_DAYS = 180
# A choice of the field Sales Taxes on Invoices on the Company.
BY_PROVINCE = "By Province of the Customer"
SALES_TEMPLATE = "Sales Taxes and Charges Template"


def is_fbr_applicable(doc):
    """True when this invoice is meant to be reported to FBR."""
    return bool(
        is_fbr_enabled(doc.get("company"))
        and cint(doc.get("custom_submit_to_fbr"))
        and not cint(doc.get("is_consolidated"))
        and not is_opening_invoice(doc)
        and not is_unreported_return(doc)
        and not get_status_without_value(doc)
    )


def is_unreported_return(doc):
    return is_adjustment_note(doc) and not get_note_type(doc)


# ============================================================
# ON SAVE AND SUBMIT
# ============================================================


def validate_before_submit(doc, method=None):
    """`before_submit` of Sales and POS Invoices."""
    if not is_fbr_enabled(doc.company):
        return
    messages, without_value = [], get_status_without_value(doc)
    if without_value and not is_reported(doc):
        doc.custom_fbr_status = without_value
    if is_fbr_applicable(doc):
        errors, messages = get_messages(doc)
        if errors:
            frappe.throw(errors, title=_("FBR Validation Failed"), as_list=True)
    elif without_value or is_unreported_return(doc):
        messages = [get_not_reportable_reason(doc)]
    # Hints are no use to a cashier with a queue of customers.
    if messages and not is_till_sale(doc):
        frappe.msgprint(messages, title=_("FBR"), indicator="orange", as_list=True, alert=True)


def follow_submit_to_fbr(doc, method=None):
    """`before_update_after_submit`: the box can be changed until FBR has the invoice."""
    if cint(doc.get("custom_submit_to_fbr")) or not doc.has_value_changed("custom_submit_to_fbr"):
        return
    from fbr_e_invoicing.api.fbr_queue import remove_from_queue

    if is_reported(doc):
        frappe.throw(_("FBR already has this invoice, so Submit to FBR stays ticked."))
    remove_from_queue(doc)


def force_today_posting_date(doc, method=None):
    """Force posting_date/time to 'today' when submitting an invoice meant for FBR."""
    if not is_fbr_applicable(doc) or is_reported(doc):
        return
    before = getdate(doc.posting_date)
    doc.set_posting_time = 1
    doc.posting_date = nowdate()
    if hasattr(doc, "posting_time"):
        doc.posting_time = now_datetime().time()
    if before != getdate(doc.posting_date):
        _move_due_dates(doc)
        currency = frappe.get_cached_value("Company", doc.company, "default_currency")
        if doc.currency != currency and not is_till_sale(doc):
            frappe.msgprint(
                _(
                    "The invoice is dated today, but the exchange rate {0} was entered for {1}. FBR gets the "
                    "value in {2} at this rate."
                ).format(flt(doc.conversion_rate), formatdate(before), currency),
                title=_("Exchange Rate"),
                indicator="orange",
            )


def _move_due_dates(doc):
    """ERPNext has set them already, for the date before. Those of payment terms count from the date
    of the invoice. One that somebody has entered stays, but nothing is due before the invoice."""
    today = getdate(doc.posting_date)

    def move(date, based_on, days, months):
        by_terms = {
            "Day(s) after invoice date": add_days(today, cint(days)),
            "Day(s) after the end of the invoice month": add_days(get_last_day(today), cint(days)),
            "Month(s) after the end of the invoice month": get_last_day(add_months(today, cint(months))),
        }.get(based_on)
        return max(getdate(by_terms or date), today)

    for row in doc.get("payment_schedule") or []:
        row.due_date = move(row.due_date, row.due_date_based_on, row.credit_days, row.credit_months)
        if row.get("discount_date"):
            validity = row.get("discount_validity")
            row.discount_date = move(
                row.discount_date, row.get("discount_validity_based_on"), validity, validity
            )
    dates = [getdate(row.due_date) for row in doc.get("payment_schedule") or []]
    if dates or doc.get("due_date"):
        doc.due_date = max([today, *(dates or [getdate(doc.due_date)])])


def set_seller_province(doc, method=None):
    """`before_validate`: an outlet may be in another province than the head office."""
    outlet = get_outlet(doc)
    if not outlet or not outlet.province or doc.docstatus:
        return
    if doc.get("custom_province") in (None, "", get_company_field(doc.company, "custom_province")):
        doc.custom_province = outlet.province


def set_buyer_province(doc, method=None):
    """`before_validate`: the province of the buyer, and the Tax Category where it depends on it.

    ERPNext looks up the tax template of an item with the Tax Category of the invoice. So the
    province only goes there if it has to choose the sales tax on services: otherwise the items
    would lose their own tax templates.
    """
    before = doc.get_doc_before_save()
    if (
        before
        and before.get("customer") != doc.customer
        and before.get("custom_fbr_buyer_province") == doc.get("custom_fbr_buyer_province")
    ):
        doc.custom_fbr_buyer_province = None
    if not doc.get("custom_fbr_buyer_province"):
        doc.custom_fbr_buyer_province = get_customer_province(doc)
    # What is sold at a till is supplied there: the POS Profile knows the taxes.
    if not doc.get("tax_category") and not cint(doc.get("is_pos")) and is_taxed_by_province(doc.company):
        doc.tax_category = doc.custom_fbr_buyer_province
        _add_province_taxes(doc)
    # A Tax Category that is a province has been chosen for this invoice.
    if province := normalise_province(doc.get("tax_category")):
        doc.custom_fbr_buyer_province = province


def is_taxed_by_province(company):
    """The province of the buyer chooses the sales tax. That is how services are taxed."""
    return is_fbr_enabled(company) and get_company_field(company, "custom_fbr_sales_taxes") == BY_PROVINCE


def get_province_template(company, province):
    """ERPNext allows one template for each Company and Tax Category."""
    return province and frappe.db.get_value(
        SALES_TEMPLATE, {"company": company, "tax_category": province, "disabled": 0}
    )


def _add_province_taxes(doc):
    """The form does it in the browser. Invoices from elsewhere get their taxes here."""
    if doc.get("taxes") or doc.get("taxes_and_charges") or doc.get("return_against"):
        return
    template = get_province_template(doc.company, doc.tax_category)
    if not template:
        return
    doc.taxes_and_charges = template
    own_fields = {*default_fields, *child_table_fields}
    for row in frappe.get_cached_doc(SALES_TEMPLATE, template).taxes:
        doc.append("taxes", {key: value for key, value in row.as_dict().items() if key not in own_fields})


@frappe.whitelist()
def get_province_taxes(company: str, province: str):
    """For the form: what changes with the Buyer Province. Nothing, unless services are sold."""
    frappe.has_permission("Company", "read", doc=company, throw=True)
    if not is_taxed_by_province(company):
        return {}
    return {"tax_category": province, "taxes_and_charges": get_province_template(company, province)}


@frappe.whitelist()
def get_further_tax_row(company: str):
    """For the button Add Further Tax: a row for the taxes table of an invoice."""
    frappe.has_permission("Company", "read", doc=company, throw=True)
    accounts = frappe.get_all(
        "Account",
        filters={"company": company, "root_type": "Liability", "is_group": 0, "disabled": 0},
        fields=["name", "account_name", "tax_rate"],
        order_by="lft",
    )
    account = next((row for row in accounts if classify_tax_account(row.name) == FURTHER_TAX), None)
    if not account:
        frappe.throw(
            _(
                "{0} has no account for Further Tax. Use Create Missing Accounts and Templates on "
                "FBR E-Invoicing Setup, or choose Further Tax as the FBR Tax Type of an account."
            ).format(company)
        )
    return {
        "charge_type": "On Net Total",
        "account_head": account.name,
        "description": account.account_name,
        "rate": flt(account.tax_rate) or FURTHER_TAX_RATE,
    }


@frappe.whitelist(methods=["POST"])
def get_pos_fee_row(company: str):
    """For the button Add POS Service Fee: a row for a template with the taxes of sales. Its account is
    created if there is none."""
    frappe.has_permission("Company", "read", doc=company, throw=True)
    accounts = frappe.get_all(
        "Account",
        filters={"company": company, "is_group": 0, "disabled": 0},
        order_by="lft",
        pluck="name",
    )
    account = next((name for name in accounts if classify_output_tax(name) == POS_FEE), None)
    if not account:
        frappe.has_permission("Account", "create", throw=True)
        account = get_or_create_account(company, POS_FEE)
    return {
        "charge_type": "Actual",
        "account_head": account,
        "description": frappe.get_cached_value("Account", account, "account_name"),
        "tax_amount": POS_FEE_AMOUNT,
    }


def is_further_tax_missing(doc):
    """Whether further tax is usually due on this invoice, and none of it is charged."""
    payload = build_invoice_payload(doc)
    if is_till_sale(doc) or any(item["furtherTax"] for item in payload["items"]):
        return False
    if payload["buyerRegistrationType"] == "Registered":
        return bool(_get_taxpayer_warning(doc, payload))
    return _is_further_tax_usual(doc, payload)


def _is_further_tax_usual(doc, payload):
    """Whether a buyer who is not registered, or not active, has to pay it for one of the items."""
    return any(
        lacks_further_tax(item, get_scenario_id(row.custom_sale_type))
        for item, row in zip(payload["items"], _get_paid_rows(doc), strict=True)
    )


def calculate_fbr_custom_taxes(doc, method=None):
    """Tax Rate and Tax Amount of each row: what the taxes table really charges on it."""
    taxes = get_charged_taxes(doc)
    for item in doc.get("items") or []:
        item.custom_tax_rate, item.custom_tax_amount = taxes[item.name]


def set_note_reason_for_pos(doc, method=None):
    """The POS screen has no place to pick a reason. What it takes back are goods."""
    if cint(doc.get("is_return")) and is_till_sale(doc):
        doc.custom_fbr_note_reason = doc.get("custom_fbr_note_reason") or "Return of goods"


# ============================================================
# WHAT IS WRONG WITH AN INVOICE
# ============================================================


@frappe.whitelist()
def validate_fbr_document(doctype: str, docname: str):
    """Check an invoice without asking FBR."""
    if doctype not in SUPPORTED_DOCTYPES:
        frappe.throw(_("Unsupported document type for FBR: {0}").format(doctype))
    frappe.has_permission(doctype, "read", doc=docname, throw=True)
    doc = frappe.get_doc(doctype, docname)
    if not is_fbr_enabled(doc.company):
        warning = _("FBR is not enabled on Company {0}").format(doc.company)
        return {"valid": True, "errors": [], "warnings": [warning]}
    errors, warnings = get_messages(doc)
    return {"valid": not errors, "errors": errors, "warnings": warnings}


def get_messages(doc):
    """(errors, warnings) of an invoice. Errors are what FBR would reject."""
    errors = _get_missing(doc)
    if errors:
        # The other checks only make sense once these are there.
        return errors, []
    try:
        payload = build_invoice_payload(doc)
    except frappe.ValidationError as error:
        frappe.clear_last_message()
        return [str(error)], []

    errors, warnings = check_payload(
        payload,
        _get_paid_rows(doc),
        at_till=is_till_sale(doc),
        exchange_rate=flt(doc.get("conversion_rate")) or 1,
    )
    if warning := _get_taxpayer_warning(doc, payload):
        warnings.append(warning)
    if warning := _get_withheld_warning(doc, payload):
        warnings.append(warning)
    errors.extend(_get_tax_template_mismatches(doc))
    if rows := _get_rows_with_uncharged_tax(doc, payload):
        (warnings if is_till_sale(doc) else errors).append(
            _(
                "Sales tax is not charged in {0}, but the Item Tax Template or the FBR Rate has one, and FBR "
                "would be told about it. Add the sales tax to the taxes table, or choose another template."
            ).format(_list_rows(rows))
        )
    warnings.extend(_get_other_retail_prices(doc))
    if free_rows := get_free_rows_left_out(doc):
        warnings.append(
            _(
                "Free of charge: {0}. FBR accepts no items without a value, so only the printed "
                "invoice shows them."
            ).format(_list_rows(free_rows))
        )
    if reason := get_not_reportable_reason(doc):
        warnings.append(reason)
    if get_note_type(doc):
        note_errors, note_warnings = _get_note_messages(doc)
        errors.extend(note_errors)
        warnings.extend(note_warnings)
    return errors, warnings


def _get_taxpayer_warning(doc, payload):
    """From what FBR said about the customer the last time it was asked."""
    if (
        is_till_sale(doc)
        or payload["buyerRegistrationType"] != "Registered"
        or any(item["furtherTax"] for item in payload["items"])
        or not _is_further_tax_usual(doc, payload)
    ):
        return ""
    status = frappe.db.get_value("Customer", doc.customer, STATUS_FIELD)
    if status == INACTIVE:
        return _("The customer is not on the Active Taxpayers List. Further Tax is usually due.")
    if status == NOT_REGISTERED:
        return _("FBR does not know the customer as registered for sales tax. Further Tax is usually due.")
    return ""


def _get_withheld_warning(doc, payload):
    """FBR takes the whole sales tax as withheld or nothing, error 0008."""
    withheld = sum(taxes["amounts"].get(SALES_TAX_WITHHELD, 0.0) for taxes in get_item_taxes(doc).values())
    told = sum(flt(item["salesTaxWithheldAtSource"]) for item in payload["items"])
    if abs(withheld - told) <= 1:
        return ""
    return _(
        "The customer withholds {0} of the sales tax. FBR can only be told that all or nothing of it is "
        "withheld, so it is told {1}. The printed invoice shows the amount."
    ).format(fmt_money(withheld), fmt_money(told))


def _get_paid_rows(doc):
    """The rows FBR gets. Free ones go along with them, or not at all."""
    return [row for row, _free_rows in get_reported_rows(doc)]


def _list_rows(rows):
    return ", ".join(_("row {0} ({1})").format(row.idx, row.item_name or row.item_code) for row in rows)


def _get_missing(doc):
    errors, paid_rows = [], _get_paid_rows(doc)
    # A cashier can do nothing about it. The sale waits in the queue until the token is there.
    if (error := get_configuration_error(doc.company)) and not is_till_sale(doc):
        errors.append(error)
    if not frappe.db.get_value("Company", doc.company, "tax_id"):
        errors.append(_("Enter the Tax ID of Company {0}: its NTN or CNIC.").format(doc.company))
    if not doc.get("custom_province"):
        errors.append(_("Choose the Seller Province."))
    if not get_buyer_province(doc):
        errors.append(_("Choose the Province on the customer, or the Buyer Province on the FBR tab."))
    if not doc.items:
        errors.append(_("At least one item is required."))

    for message, rows in (
        (_("HS Code is missing in {0}."), [row for row in paid_rows if not row.get("custom_hs_code")]),
        (_("Sale Type is missing in {0}."), [row for row in paid_rows if not row.get("custom_sale_type")]),
        (
            _("No sales tax in {0}. Choose an Item Tax Template or add the tax to the taxes table."),
            _get_rows_without_tax(doc, paid_rows),
        ),
    ):
        if rows:
            errors.append(message.format(_list_rows(rows)))
    return errors


def _get_rows_without_tax(doc, rows):
    """Rows for which there is no rate that could be reported."""
    item_taxes = get_item_taxes(doc)

    def has_rate(row):
        return bool(
            row.item_tax_template
            or {SALES_TAX, FED}.intersection(item_taxes[row.name]["rates"])
            or get_scenario_id(row.get("custom_sale_type")) in SCENARIOS_WITHOUT_TAX
            or get_rate_details(row)["custom_fbr_rate"]
        )

    return [row for row in rows if not has_rate(row)]


def _get_rows_with_uncharged_tax(doc, payload):
    """ERPNext does not always add the tax of the templates to the taxes table, for example not for
    invoices of other programs. A return goes the way of its original."""
    if cint(doc.get("is_return")) or has_sales_tax_row(doc):
        return []
    taxes = get_item_taxes(doc)
    return [
        row
        for row, item in zip(_get_paid_rows(doc), payload["items"], strict=True)
        if flt(item["salesTaxApplicable"]) and not taxes[row.name]["amounts"].get(FED)
    ]


def _get_note_messages(doc):
    errors, warnings = [], []
    if not doc.get("custom_fbr_note_reason"):
        errors.append(_("Reason for Note is required on the FBR tab"))
    if not doc.get("return_against"):
        return errors, warnings

    original_date = frappe.db.get_value(doc.doctype, doc.return_against, "posting_date")
    # Invoices meant for FBR get today's date on submit.
    if original_date and getdate(nowdate()) > getdate(add_days(original_date, NOTE_WINDOW_DAYS)):
        warnings.append(
            _(
                "The original invoice is older than {0} days. FBR rejects such notes unless "
                "the Commissioner has extended the period."
            ).format(NOTE_WINDOW_DAYS)
        )
    other_note = frappe.db.get_value(
        doc.doctype,
        {
            "return_against": doc.return_against,
            "name": ["!=", doc.name],
            "docstatus": 1,
            "custom_fbr_invoice_number": ["is", "set"],
        },
    )
    if other_note:
        warnings.append(
            _("FBR already has the note {0} for this invoice and may reject another one.").format(other_note)
        )
    return errors, warnings


def _get_other_retail_prices(doc):
    """The price on the row is the one of the day it was entered, or was changed by hand."""
    messages = []
    for row in [] if cint(doc.get("is_return")) else _get_paid_rows(doc):
        used = flt(row.get(RETAIL_PRICE_FIELD), 2)
        listed = flt(get_row_price({**row.as_dict(), RETAIL_PRICE_FIELD: 0}), 2)
        if used and used != listed:
            messages.append(
                _("Row {0}: the retail price is {1}, but on the Item it is {2}").format(
                    row.idx, fmt_money(used), fmt_money(listed)
                )
            )
    return messages


def _get_tax_template_mismatches(doc):
    """Catch rows taxed by more than their own Item Tax Template.

    This happens when the taxes table lists several sales tax accounts, all of
    which apply on top of each other.
    """
    if not has_sales_tax_row(doc):
        return []

    messages = []
    item_taxes = get_item_taxes(doc)
    for row in _get_paid_rows(doc):
        rate = item_taxes[row.name]["rates"].get(SALES_TAX)
        expected = get_template_rates(row.item_tax_template).get(SALES_TAX)
        if None not in (rate, expected) and abs(rate - expected) > 0.001:
            messages.append(
                _(
                    "Row {0}: the taxes table charges {1}% sales tax, but Item Tax "
                    "Template {2} is {3}%. Remove the sales tax rows that do not apply."
                ).format(row.idx, flt(rate, 4), row.item_tax_template, flt(expected, 4))
            )
    return messages
