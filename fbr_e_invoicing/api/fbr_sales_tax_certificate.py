"""The certificate about sales tax that was withheld from a supplier, rule 150ZZI(8) of the Sales Tax
Rules 2006: name and registration number of the supplier, description of the goods, and the tax."""

import frappe
from frappe import _
from frappe.utils import cint, cstr, flt, format_date, getdate, money_in_words

from fbr_e_invoicing.api.fbr_documents import as_lines, get_notice, get_tax_numbers
from fbr_e_invoicing.api.fbr_letterhead import get_letterhead, get_signature_image
from fbr_e_invoicing.api.fbr_notes import get_purchase_items
from fbr_e_invoicing.api.fbr_purchase import NUMBER_FIELD
from fbr_e_invoicing.api.fbr_withheld_sales_tax import ACCOUNTS, ROW_FIELD, RULE_FIELD


def get_certificate_data(doc):
    """What the print of a Purchase Invoice shows."""
    service_account = frappe.get_cached_value("Company", doc.company, ACCOUNTS["Sales Tax on Services"][0])
    rows = [
        frappe._dict(
            amount=abs(flt(row.base_tax_amount_after_discount_amount, 2)),
            is_service=row.account_head == service_account,
        )
        for row in doc.taxes
        if cint(row.get(ROW_FIELD))
    ]
    withheld = flt(sum(row.amount for row in rows), 2)
    items = get_purchase_items(doc)
    currency = frappe.get_cached_value("Company", doc.company, "default_currency")
    supplier, title = doc.supplier_name or doc.supplier, _("Certificate of Sales Tax Withheld")
    numbers = get_tax_numbers("Supplier", doc.supplier)
    facts = [
        (_("Certificate No"), doc.name),
        (_("Date"), format_date(doc.posting_date)),
        (_("Supplier Invoice"), cstr(doc.bill_no)),
        (_("Supplier Invoice Date"), format_date(doc.bill_date)),
        (_("FBR Invoice No"), cstr(doc.get(NUMBER_FIELD))),
    ]
    details = [title, *facts[:2], (_("Supplier"), supplier), (_("Withheld"), f"{withheld:,.2f}")]
    return frappe._dict(
        letterhead=get_letterhead(doc, details),
        title=title,
        notice=_get_notice(doc, withheld),
        supplier=supplier,
        supplier_facts=[
            (label, value)
            for label, value in (
                (_("Address"), as_lines(doc.get("address_display"))),
                (numbers.label, numbers.ntn or "-"),
                (_("STRN"), numbers.strn),
            )
            if value
        ],
        facts=[(label, value) for label, value in facts if value],
        items=items,
        value=flt(sum(item.value for item in items), 2),
        tax=flt(sum(item.tax for item in items), 2),
        rule=_(cstr(doc.get(RULE_FIELD))),
        withheld=withheld,
        # In the middle of a sentence.
        in_words=cstr(money_in_words(withheld, currency)).rstrip("."),
        currency=currency,
        month=getdate(doc.posting_date).strftime("%B %Y"),
        paid_to_province=bool(rows) and all(row.is_service for row in rows),
        signature=get_signature_image(doc),
    )


def _get_notice(doc, withheld):
    if notice := get_notice(doc):
        return notice
    if not withheld:
        return _("NO SALES TAX WAS WITHHELD ON THIS INVOICE")
    return _("RETURN: THIS TAX IS NO LONGER WITHHELD") if cint(doc.get("is_return")) else ""
