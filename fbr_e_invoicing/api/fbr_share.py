"""Sending an invoice to the customer by WhatsApp.

The browser opens WhatsApp with a text and a link to the invoice, and the user sends it from there. This
server passes nothing on by itself. The link is the one that Frappe puts into emails: whoever has it can
read this invoice, until the days in System Settings > Document Share Key Expiry are over.
"""

import re
from urllib.parse import quote, urlencode

import frappe
from frappe import _
from frappe.translate import print_language
from frappe.utils import cint, cstr, flt, fmt_money, formatdate, get_url

from fbr_e_invoicing.api.fbr_acceptance import get_print_format
from fbr_e_invoicing.api.fbr_print_formats import get_default_format
from fbr_e_invoicing.api.fbr_status import SUPPORTED_DOCTYPES, get_invoice_number

WHATSAPP = "https://wa.me/"
PAKISTAN = "92"


@frappe.whitelist(methods=["POST"])
def get_whatsapp_link(doctype: str, docname: str):
    """The address that opens WhatsApp with the invoice, written to the customer if a number is known."""
    if doctype not in SUPPORTED_DOCTYPES:
        frappe.throw(_("Unsupported document type for FBR: {0}").format(doctype))
    doc = frappe.get_doc(doctype, docname)
    # It hands out the invoice in the same way as an email with a link.
    doc.check_permission("email")
    if doc.docstatus != 1:
        frappe.throw(_("Only submitted invoices can be sent to a customer."))
    phone = doc.get("contact_mobile") or frappe.db.get_value("Customer", doc.customer, "mobile_no")
    return f"{WHATSAPP}{get_whatsapp_number(phone)}?{urlencode({'text': _get_text(doc)}, quote_via=quote)}"


def get_whatsapp_number(phone):
    """The digits with the country code. Without a usable number WhatsApp asks for the contact."""
    # Two numbers in one field: the first one.
    phone = re.split(r"[,;/]", cstr(phone))[0].strip()
    digits = re.sub(r"\D", "", phone)
    if digits.startswith("00"):
        digits = digits[2:]
    elif not phone.startswith("+"):
        if digits.startswith("0"):
            digits = PAKISTAN + digits[1:]
        elif re.fullmatch(r"3\d{9}", digits):
            digits = PAKISTAN + digits
    return digits if 11 <= len(digits) <= 15 else ""


def _get_text(doc):
    with print_language(doc.get("language")):
        amount = fmt_money(flt(doc.rounded_total) or flt(doc.grand_total), currency=doc.currency)
        lines = [
            cstr(doc.company),
            _("Invoice {0} of {1}: {2}").format(doc.name, formatdate(doc.posting_date), amount),
        ]
        if get_invoice_number(doc) and not cint(doc.get("custom_fbr_sandbox")):
            lines.append(_("FBR Invoice Number: {0}").format(get_invoice_number(doc)))
    return "\n".join([*lines, _get_link(doc)])


def _get_link(doc):
    # What FBR has recorded has to show its logo and QR code.
    get_format = get_print_format if get_invoice_number(doc) else get_default_format
    arguments = {"format": get_format(doc.doctype), "key": doc.get_document_share_key()}
    if language := doc.get("language"):
        arguments["_lang"] = language
    arguments = {name: value for name, value in arguments.items() if value}
    return get_url(f"/{quote(doc.doctype)}/{quote(doc.name)}?{urlencode(arguments, quote_via=quote)}")
