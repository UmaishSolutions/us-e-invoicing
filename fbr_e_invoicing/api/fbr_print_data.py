"""An invoice as FBR knows it, with everything its print has to show."""

import json

import frappe
from frappe import _
from frappe.utils import cint, cstr, flt, format_date, format_time, getdate, strip_html

from fbr_e_invoicing.api.build_fbr_payload import (
    build_invoice_data,
    get_free_rows_left_out,
    get_item_description,
    get_reported_rows,
)
from fbr_e_invoicing.api.fbr_advance import get_advance_print_details
from fbr_e_invoicing.api.fbr_encryption import UnreadableRecordError, decrypt_text
from fbr_e_invoicing.api.fbr_letterhead import get_letterhead
from fbr_e_invoicing.api.fbr_tax import FED, classify_tax_account, get_item_taxes
from fbr_e_invoicing.api.fbr_validation import is_fbr_applicable
from fbr_e_invoicing.utils import is_fbr_enabled

TOTAL_FIELDS = (
    "valueSalesExcludingST",
    "salesTaxApplicable",
    "salesTaxWithheldAtSource",
    "extraTax",
    "furtherTax",
    "fedPayable",
    "discount",
    "totalValues",
)


def get_print_data(doc):
    """Everything rule 150R(13) of the Sales Tax Rules wants on an invoice.

    A reported invoice prints exactly what was sent to FBR, even if the customer or
    item has changed since.
    """
    reported = _get_reported_payload(doc)
    invoice = reported or build_invoice_data(doc)
    totals = {
        fieldname: flt(sum(flt(item.get(fieldname)) for item in invoice["items"]), 2)
        for fieldname in TOTAL_FIELDS
    }
    grand_total = abs(flt(doc.get("base_grand_total")))
    company = frappe.get_cached_doc("Company", doc.company)
    title = _get_title(doc, invoice["invoiceType"])
    notice = _get_notice(doc)
    details = [
        title,
        ("", notice),
        (_("Invoice No"), doc.name),
        (_("Date"), " ".join([format_date(invoice["invoiceDate"]), _get_time(doc)])),
        (_("Value"), f"{totals['valueSalesExcludingST']:,.2f}"),
        (_("Sales Tax"), f"{totals['salesTaxApplicable']:,.2f}"),
        (_("Grand Total"), f"{company.default_currency} {grand_total:,.2f}"),
    ]
    seller = {
        "name": invoice["sellerBusinessName"],
        "address": invoice["sellerAddress"],
        "ntn": invoice["sellerNTNCNIC"],
    }

    return frappe._dict(
        letterhead=get_letterhead(doc, details, seller),
        title=title,
        notice=notice,
        invoice=invoice,
        totals=totals,
        other_charges=flt(grand_total - totals["totalValues"], 2),
        grand_total=grand_total,
        currency=company.default_currency,
        time=_get_time(doc),
        tax_period=getdate(invoice["invoiceDate"]).strftime("%b-%Y"),
        software_registration_no=company.get("custom_fbr_software_registration_no") or "",
        buyer_stn=frappe.db.get_value("Customer", doc.customer, "stn") or "",
        fed_details=_get_fed_details(doc),
        # FBR accepts no items without a value, but the customer got them.
        free_items=[
            frappe._dict(
                description=get_item_description(row),
                hs_code=row.get("custom_hs_code") or "",
                quantity=abs(flt(row.qty)),
                uom=row.uom or "",
            )
            for row in get_free_rows_left_out(doc)
        ],
        note=_get_note_details(doc),
        paid=_get_payments(doc),
        advance=get_advance_print_details(doc),
        signature=_get_signature(doc),
        income_tax_note=_get_income_tax_note(company),
        # It takes the size of the paper from the page. Later versions have it in the print format.
        uses_wkhtmltopdf="wkhtmltopdf" in cstr(frappe.get_meta("Print Format").get_options("pdf_generator")),
    )


def _get_time(doc):
    return format_time(doc.posting_time, "HH:mm") if doc.get("posting_time") else ""


def _get_income_tax_note(company):
    if not cint(company.get("custom_fbr_print_income_tax_note")):
        return ""
    return company.get("custom_fbr_income_tax_note") or _(
        "Income tax is to be withheld under section 153 of the Income Tax Ordinance, 2001 at "
        "the rate that applies to this payment. Please deposit the tax withheld and send us "
        "the prescribed certificate of deduction."
    )


def _get_success_log(doc, fields):
    if not doc.get("custom_fbr_invoice_number"):
        return None
    return frappe.db.get_value(
        "FBR Logs",
        {
            "document_type": doc.doctype,
            "document_name": doc.name,
            "status": "Success",
            "fbr_invoice_number": doc.custom_fbr_invoice_number,
        },
        fields,
        order_by="creation desc",
        as_dict=True,
    )


def _get_reported_payload(doc):
    log = _get_success_log(doc, ["request_payload"])
    try:
        return json.loads(decrypt_text(log.request_payload)) or None if log else None
    except (ValueError, UnreadableRecordError):
        return None


def _get_signature(doc):
    log = _get_success_log(doc, ["digital_signature", "signed_by", "certificate_serial_no", "submitted_at"])
    return log if log and log.digital_signature else None


def _get_title(doc, invoice_type):
    if invoice_type == "Sale Invoice":
        if cint(doc.get("custom_fbr_is_advance")):
            return _("ADVANCE RECEIPT INVOICE")
        return _("SALES TAX INVOICE")
    # A return stays the seller's credit note, whatever FBR calls it.
    return _("CREDIT NOTE") if cint(doc.get("is_return")) else _("DEBIT NOTE")


def _get_notice(doc):
    if doc.get("custom_fbr_correction") == "Cancelled":
        return _("CANCELLED AT FBR")
    if doc.get("custom_fbr_invoice_number"):
        return _("SANDBOX TEST - NOT A TAX INVOICE") if cint(doc.get("custom_fbr_sandbox")) else ""
    if doc.docstatus != 1:
        return _("DRAFT - NOT A TAX INVOICE") if is_fbr_enabled(doc.company) else ""
    if is_fbr_applicable(doc):
        # Rule 150XC
        return _("ISSUED IN OFFLINE MODE - not yet uploaded to FBR")
    return ""


def _get_fed_details(doc):
    """{number of the item at FBR: text}, the excise particulars of rule 150R(13)(aa) to (ff)."""
    accounts = {
        tax.account_head for tax in doc.get("taxes") or [] if classify_tax_account(tax.account_head) == FED
    }
    if not accounts:
        return {}
    duty = ", ".join(sorted(cstr(frappe.get_cached_value("Account", a, "account_name")) for a in accounts))
    has_sro_fields = frappe.db.has_column("Item", "custom_fbr_fed_sro_schedule_no")

    details = {}
    taxes = get_item_taxes(doc)
    for number, (row, _free_rows) in enumerate(get_reported_rows(doc), 1):
        amount = taxes[row.name]["amounts"].get(FED)
        if not amount:
            continue
        rate = taxes[row.name]["rates"].get(FED)
        parts = [strip_html(duty)]
        if rate:
            parts.append(f"{flt(rate, 4):g}%")
        parts.append(_("price per unit {0}").format(f"{abs(flt(row.base_net_rate)):,.2f}"))
        parts.append(_("amount {0}").format(f"{amount:,.2f}"))
        if has_sro_fields and row.item_code:
            sro = frappe.get_cached_value(
                "Item",
                row.item_code,
                ["custom_fbr_fed_sro_schedule_no", "custom_fbr_fed_sro_item_serial_no"],
            )
            if sro and sro[0]:
                parts.append(_("SRO {0}, serial {1}").format(sro[0], sro[1] or "-"))
        details[number] = "; ".join(parts)
    return details


def _get_payments(doc):
    """[(label, amount)]: what was paid at the till."""
    rows = [
        (row.mode_of_payment, abs(flt(row.base_amount)))
        for row in doc.get("payments") or []
        if flt(row.base_amount)
    ]
    rounded = abs(flt(doc.get("base_rounded_total")))
    if rows and rounded and rounded != abs(flt(doc.base_grand_total)):
        rows.insert(0, (_("Rounded Total"), rounded))
    if change := flt(doc.get("base_change_amount")):
        rows.append((_("Change"), change))
    return rows


def _get_note_details(doc):
    if not doc.get("return_against"):
        return None
    return frappe._dict(
        reason=doc.get("custom_fbr_note_reason") or "",
        original=doc.return_against,
        original_date=frappe.db.get_value(doc.doctype, doc.return_against, "posting_date"),
    )
