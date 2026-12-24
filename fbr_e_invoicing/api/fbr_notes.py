"""Debit and credit notes, rules 20 and 21 of the Sales Tax Rules 2006.

Whoever returns goods issues a debit note to the supplier (rule 20). Whoever supplied something whose
value changes issues a debit or credit note to the buyer (rule 21), and shows the value and the tax
of the original invoice, the revised ones and the difference.
"""

from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import cint, cstr, flt, format_date

from fbr_e_invoicing.api.build_fbr_payload import get_item_description
from fbr_e_invoicing.api.fbr_documents import (
    as_lines,
    get_name_beside_description,
    get_notice,
    get_tax_numbers,
)
from fbr_e_invoicing.api.fbr_letterhead import get_letterhead, get_signature_image
from fbr_e_invoicing.api.fbr_purchase import NUMBER_FIELD
from fbr_e_invoicing.api.fbr_tax import (
    NOT_REPORTED,
    SALES_TAX_WITHHELD,
    get_bucket_by_name,
    iter_tax_details,
)
from fbr_e_invoicing.api.fbr_withheld_sales_tax import ROW_FIELD


def get_changes(doc, get_amounts):
    """What the note does to its original invoice: {label, value, tax, strong} in the order of the
    calculation. `get_amounts` returns (value, tax) of an invoice, both positive."""
    original = frappe.get_doc(doc.doctype, doc.return_against)
    rows = [
        frappe._dict(zip(("value", "tax"), get_amounts(original), strict=True), label=_("Original Invoice"))
    ]
    if earlier := _get_earlier_notes(doc):
        amounts = [_get_signed_amounts(note, get_amounts) for note in earlier]
        rows.append(
            frappe._dict(
                label=_("Earlier Notes"),
                value=sum(value for value, _tax in amounts),
                tax=sum(tax for _value, tax in amounts),
            )
        )
    rows.append(
        frappe._dict(
            zip(("value", "tax"), _get_signed_amounts(doc, get_amounts), strict=True), label=_("This Note")
        )
    )
    rows.append(
        frappe._dict(
            label=_("Revised"),
            value=flt(sum(row.value for row in rows), 2),
            tax=flt(sum(row.tax for row in rows), 2),
            strong=True,
        )
    )
    return rows


def _get_signed_amounts(note, get_amounts):
    sign = -1 if cint(note.get("is_return")) else 1
    return [sign * amount for amount in get_amounts(note)]


def _get_earlier_notes(doc):
    filters = {"return_against": doc.return_against, "docstatus": 1, "name": ["!=", doc.name or ""]}
    if doc.docstatus:
        filters["creation"] = ["<", doc.creation]
    names = frappe.get_all(doc.doctype, filters=filters, order_by="creation", pluck="name")
    return [frappe.get_doc(doc.doctype, name) for name in names]


# ============================================================
# THE BUYER'S DEBIT NOTE
# ============================================================


def get_debit_note_data(doc):
    """What the print of a returned Purchase Invoice shows."""
    is_note = bool(cint(doc.get("is_return")))
    original = (
        frappe.db.get_value(
            "Purchase Invoice",
            doc.return_against,
            ["name", "bill_no", "bill_date", "posting_date", NUMBER_FIELD],
            as_dict=True,
        )
        if doc.get("return_against")
        else None
    )
    items = get_purchase_items(doc)
    value = flt(sum(item.value for item in items), 2)
    tax = flt(sum(item.tax for item in items), 2)
    # The value of the note does not depend on who pays the tax to FBR.
    withheld = sum(
        flt(row.base_tax_amount_after_discount_amount) for row in doc.taxes if cint(row.get(ROW_FIELD))
    )
    total = abs(flt(doc.base_grand_total) + withheld)
    currency = frappe.get_cached_value("Company", doc.company, "default_currency")
    title = _("DEBIT NOTE")
    notice = get_notice(doc) if is_note else _("THIS PURCHASE INVOICE IS NOT A RETURN")
    supplier = doc.supplier_name or doc.supplier
    original_no = original and (original.bill_no or original.name)
    details = [
        title,
        ("", notice),
        (_("No"), doc.name),
        (_("Date"), format_date(doc.posting_date)),
        (_("Supplier"), supplier),
        (_("Against Invoice"), original_no),
        (_("Value"), f"{value:,.2f}"),
        (_("Sales Tax"), f"{tax:,.2f}"),
    ]
    return frappe._dict(
        letterhead=get_letterhead(doc, details),
        title=title,
        notice=notice,
        supplier=supplier,
        supplier_address=as_lines(doc.get("address_display")),
        supplier_numbers=get_tax_numbers("Supplier", doc.supplier),
        original=original
        and frappe._dict(
            number=original_no,
            date=original.bill_date or original.posting_date,
            fbr_number=cstr(original.get(NUMBER_FIELD)),
        ),
        # What the supplier has issued for the same return.
        credit_note=frappe._dict(number=doc.bill_no, date=doc.bill_date) if doc.get("bill_no") else None,
        reason=doc.get("custom_fbr_note_reason") or "",
        items=items,
        value=value,
        tax=tax,
        other=flt(total - value - tax, 2),
        total=total,
        currency=currency,
        changes=get_changes(doc, _get_purchase_amounts) if is_note and original else [],
        signature=get_signature_image(doc),
    )


def get_purchase_items(doc):
    """The rows of a Purchase Invoice with their sales tax, in company currency and all positive."""
    taxes = _get_sales_taxes(doc)
    return [
        frappe._dict(
            name=get_name_beside_description(row),
            description=get_item_description(row),
            hs_code=(frappe.get_cached_value("Item", row.item_code, "custom_hs_code") or "")
            if row.item_code
            else "",
            qty=abs(flt(row.qty)),
            uom=row.uom,
            value=abs(flt(row.base_net_amount)),
            rate=taxes[row.name].rate,
            tax=taxes[row.name].amount,
        )
        for row in doc.items
    ]


def _get_purchase_amounts(doc):
    taxes = _get_sales_taxes(doc)
    value = sum(abs(flt(row.base_net_amount)) for row in doc.items)
    return flt(value, 2), flt(sum(tax.amount for tax in taxes.values()), 2)


def _get_sales_taxes(doc):
    """{item row name: {rate, amount}} of everything that is sales tax to FBR or a province, also if
    it was booked as a cost."""
    result = defaultdict(lambda: frappe._dict(rate=0.0, amount=0.0))
    details = iter_tax_details(doc)
    accounts = {tax.name: tax.account_head for tax in doc.get("taxes") or []}
    for item_name, tax_name, rate, amount in details:
        if _is_sales_tax(accounts[tax_name]):
            result[item_name].rate += flt(rate)
            result[item_name].amount += abs(flt(amount))
    for row in result.values():
        row.amount = flt(row.amount, 2)
    return result


def _is_sales_tax(account):
    row = (
        frappe.get_cached_value(
            "Account", account, ["account_name", "account_type", "custom_fbr_tax_type"], as_dict=True
        )
        or frappe._dict()
    )
    bucket = row.custom_fbr_tax_type or get_bucket_by_name(row.account_name or account, row.account_type)
    return bucket not in (NOT_REPORTED, SALES_TAX_WITHHELD)
