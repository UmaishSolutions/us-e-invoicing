"""What the FBR print formats need: the QR code and the invoice as FBR knows it."""

import base64
import json
from io import BytesIO

import frappe
from frappe import _
from frappe.utils import cint, cstr, flt, getdate, strip_html

from fbr_e_invoicing.api.build_fbr_payload import build_invoice_data
from fbr_e_invoicing.api.fbr_advance import get_advance_print_details
from fbr_e_invoicing.api.fbr_tax import FED, classify_tax_account, get_item_taxes

# DI API specification v1.12, section 6: version 2 (25 x 25 modules), 1 x 1 inch.
QR_VERSION = 2
QR_QUIET_ZONE = 4
QR_SCALE = 9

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


def fbr_qr_code(text):
    """QR code of an FBR Invoice Number as an <img>. Nothing leaves the server."""
    text = cstr(text).strip()
    if not text:
        return ""
    return (
        f'<img src="data:image/png;base64,{base64.b64encode(_get_qr_png(text)).decode()}" '
        'alt="FBR QR Code" '
        'style="width:1in !important; height:1in !important; max-width:none !important;">'
    )


def _get_qr_modules(text):
    import pyqrcode

    try:
        code = pyqrcode.create(text, error="M", version=QR_VERSION, mode="alphanumeric")
    except ValueError:
        # Not an FBR Invoice Number: whatever size it takes.
        code = pyqrcode.create(text, error="M")
    return code.code


def _get_qr_png(text):
    from PIL import Image

    modules = _get_qr_modules(text)
    size = len(modules)
    image = Image.new("1", (size + 2 * QR_QUIET_ZONE,) * 2, 1)
    for y, row in enumerate(modules):
        for x, dark in enumerate(row):
            if cint(dark):
                image.putpixel((x + QR_QUIET_ZONE, y + QR_QUIET_ZONE), 0)
    image = image.resize((image.width * QR_SCALE,) * 2, Image.Resampling.NEAREST)
    output = BytesIO()
    image.save(output, "PNG")
    return output.getvalue()


def get_fbr_print_data(doc):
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

    return frappe._dict(
        title=_get_title(doc, invoice["invoiceType"]),
        notice=_get_notice(doc),
        invoice=invoice,
        totals=totals,
        other_charges=flt(grand_total - totals["totalValues"], 2),
        grand_total=grand_total,
        currency=company.default_currency,
        tax_period=getdate(invoice["invoiceDate"]).strftime("%b-%Y"),
        software_registration_no=company.get("custom_fbr_software_registration_no") or "",
        buyer_stn=frappe.db.get_value("Customer", doc.customer, "stn") or "",
        fed_details=_get_fed_details(doc),
        note=_get_note_details(doc),
        advance=get_advance_print_details(doc),
        signature=_get_signature(doc),
        income_tax_note=_get_income_tax_note(company),
    )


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
        return json.loads(log.request_payload or "") or None if log else None
    except ValueError:
        return None


def _get_signature(doc):
    log = _get_success_log(
        doc, ["digital_signature", "signed_by", "certificate_serial_no", "submitted_at"]
    )
    return log if log and log.digital_signature else None


def _get_title(doc, invoice_type):
    if invoice_type == "Sale Invoice":
        if cint(doc.get("custom_fbr_is_advance")):
            return _("ADVANCE RECEIPT INVOICE")
        return _("SALES TAX INVOICE")
    # A return stays the seller's credit note, whatever FBR calls it.
    return _("CREDIT NOTE") if cint(doc.get("is_return")) else _("DEBIT NOTE")


def _get_notice(doc):
    from fbr_e_invoicing.api.fbr_validation import is_fbr_applicable

    correction = doc.get("custom_fbr_correction")
    if correction == "Cancelled":
        return _("CANCELLED AT FBR")
    if doc.docstatus == 1 and not doc.get("custom_fbr_invoice_number") and is_fbr_applicable(doc):
        # Rule 150XC
        return _("ISSUED IN OFFLINE MODE - not yet uploaded to FBR")
    return ""


def _get_fed_details(doc):
    """{item row number: text} with the excise particulars of rule 150R(13)(aa) to (ff)."""
    accounts = {
        tax.account_head
        for tax in doc.get("taxes") or []
        if classify_tax_account(tax.account_head) == FED
    }
    if not accounts:
        return {}
    duty = ", ".join(
        sorted(cstr(frappe.get_cached_value("Account", a, "account_name")) for a in accounts)
    )
    has_sro_fields = frappe.db.has_column("Item", "custom_fbr_fed_sro_schedule_no")

    details = {}
    taxes = get_item_taxes(doc)
    for row in doc.items:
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
        details[row.idx] = "; ".join(parts)
    return details


def _get_note_details(doc):
    if not doc.get("return_against"):
        return None
    return frappe._dict(
        reason=doc.get("custom_fbr_note_reason") or "",
        original=doc.return_against,
        original_date=frappe.db.get_value(doc.doctype, doc.return_against, "posting_date"),
    )
