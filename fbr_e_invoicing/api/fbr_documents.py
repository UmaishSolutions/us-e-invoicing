"""The papers around an invoice: quotations, orders, delivery challans and payments.

FBR has nothing to do with them. They have the design of the invoice, so that a customer gets one
set of papers. What an invoice says about its order and its payment is here as well.
"""

import re
from html import unescape

import frappe
from frappe import _
from frappe.utils import cint, cstr, flt, format_date, getdate, money_in_words, nowdate, strip_html

from fbr_e_invoicing.api.build_fbr_payload import get_item_description
from fbr_e_invoicing.api.fbr_letterhead import get_letterhead, get_signature_image
from fbr_e_invoicing.api.fbr_reference import get_tax_id_label
from fbr_e_invoicing.utils import get_company_field

# Terms and conditions that fit into half the width of a page, next to the totals.
MAX_LINES_BESIDE, MAX_LENGTH_BESIDE = 8, 400
SALES = ("Quotation", "Sales Order", "Delivery Note")
# The first that is filled in is printed. The last one is the STRN.
PARTY_NUMBERS = {
    "Customer": ("tax_id", "ntn", "nic", "stn"),
    "Supplier": ("tax_id", "custom_cnic", "custom_stn"),
}


def get_document_data(doc):
    """What the print of a Quotation, Sales Order, Delivery Note or Purchase Order shows."""
    # A challan goes with the goods. What they cost is nobody's business on the way.
    priced = doc.doctype != "Delivery Note"
    title = _get_title(doc)
    party = _get_party(doc)
    totals = _get_totals(doc) if priced else frappe._dict(rows=[], use_net=False)
    details = [
        title,
        ("", get_notice(doc)),
        (_("No"), doc.name),
        (_("Date"), _get_date(doc)),
        ("", party.name),
    ]
    if priced:
        details.append((_("Grand Total"), f"{doc.currency} {flt(doc.grand_total):,.2f}"))
    return frappe._dict(
        letterhead=get_letterhead(doc, details),
        title=title,
        notice=get_notice(doc),
        party=party,
        facts=_get_facts(doc),
        priced=priced,
        items=_get_items(doc, totals.use_net),
        total_qty=abs(flt(doc.get("total_qty"))),
        totals=totals.rows,
        in_words=doc.get("in_words") if priced else "",
        payment=get_payment_info(doc) if priced else frappe._dict(),
        terms=arrange_terms(doc.get("terms")),
        signature=get_signature_image(doc),
        signatures=_get_signature_labels(doc),
    )


def arrange_terms(text):
    """Short terms fit `beside` the totals. Long ones need the whole width `below` them."""
    text = cstr(text) if strip_html(cstr(text)).strip() else ""
    lines = len(re.findall("<(?:p|li|br|div|tr)[ >/]", text))
    is_long = lines > MAX_LINES_BESIDE or len(strip_html(text)) > MAX_LENGTH_BESIDE
    return frappe._dict(beside="" if is_long else text, below=text if is_long else "")


def get_notice(doc):
    return {0: _("DRAFT"), 2: _("CANCELLED")}.get(doc.docstatus, "")


def _get_title(doc):
    if heading := doc.get("select_print_heading") or doc.get("print_heading"):
        return _(heading)
    if doc.doctype == "Delivery Note":
        return _("GOODS RETURN NOTE") if cint(doc.get("is_return")) else _("DELIVERY CHALLAN")
    return {
        "Quotation": _("QUOTATION"),
        "Sales Order": _("SALES ORDER"),
        "Purchase Order": _("PURCHASE ORDER"),
    }[doc.doctype]


def _get_date(doc):
    return format_date(doc.get("posting_date") or doc.get("transaction_date"))


# ============================================================
# WHO, AND WHAT IT BELONGS TO
# ============================================================


def _get_party(doc):
    """[(label, text)] in `rows`: the customer or supplier, as the document knows it."""
    if doc.doctype == "Quotation":
        doctype, name = doc.quotation_to, doc.party_name
    else:
        doctype = "Customer" if doc.doctype in SALES else "Supplier"
        name = doc.get(doctype.lower())
    party_name = doc.get("customer_name") or doc.get("supplier_name") or name
    address, deliver_to = as_lines(doc.get("address_display")), as_lines(_get_shipping_address(doc))
    if doc.doctype == "Delivery Note" and deliver_to:
        address = []
    numbers = get_tax_numbers(doctype, name)
    phone = cstr(doc.get("contact_mobile") or doc.get("contact_phone")).strip()
    rows = [
        (_("Address"), address),
        (_("Deliver To"), deliver_to if deliver_to != address else []),
        (numbers.label, numbers.ntn),
        (_("STRN"), numbers.strn),
        (
            _("Contact"),
            ", ".join(part for part in (strip_html(cstr(doc.get("contact_display"))), phone) if part),
        ),
    ]
    return frappe._dict(
        label=_("Supplier") if doctype == "Supplier" else _("Customer"),
        name=party_name,
        rows=[(label, value) for label, value in rows if value],
    )


def _get_shipping_address(doc):
    # On a Purchase Order, `shipping_address` is the name of the address.
    return doc.get("shipping_address_display") or (
        "" if doc.doctype == "Purchase Order" else doc.get("shipping_address")
    )


def as_lines(html):
    """An address as ERPNext shows it, as lines of plain text."""
    text = unescape(strip_html(cstr(html).replace("<br>", "\n")))
    return [line.strip() for line in text.split("\n") if line.strip()]


def get_tax_numbers(doctype, name):
    """NTN or CNIC, and STRN, of a Customer or Supplier. Leads have none."""
    values = []
    if name and doctype in PARTY_NUMBERS:
        values = frappe.db.get_value(doctype, name, PARTY_NUMBERS[doctype]) or []
    *tax_ids, strn = values or [""]
    ntn = next((cstr(tax_id) for tax_id in tax_ids if tax_id), "")
    return frappe._dict(label=get_tax_id_label(ntn), ntn=ntn, strn=cstr(strn))


def _get_facts(doc):
    """[(label, text)]: numbers and dates of the document."""
    rows = [(_("No"), doc.name), (_("Date"), _get_date(doc))]
    if doc.doctype == "Quotation":
        rows.append((_("Valid Until"), format_date(doc.get("valid_till"))))
    elif doc.doctype == "Sales Order":
        rows.append((_("Delivery Date"), format_date(doc.get("delivery_date"))))
        rows.append((_("Customer's Order"), _with_date(doc.get("po_no"), doc.get("po_date"))))
    elif doc.doctype == "Purchase Order":
        rows.append((_("Required By"), format_date(doc.get("schedule_date"))))
    else:
        rows += [
            (_("Returned From"), doc.get("return_against")),
            (_("Customer's Order"), _with_date(doc.get("po_no"), doc.get("po_date"))),
            (_("Sales Order"), _join_links(doc, "against_sales_order")),
            (_("Invoice"), _join_links(doc, "against_sales_invoice")),
            (_("Transporter"), doc.get("transporter_name")),
            (_("Vehicle No"), doc.get("vehicle_no")),
            (_("Driver"), doc.get("driver_name")),
            (_("Bilty No"), _with_date(doc.get("lr_no"), doc.get("lr_date"))),
        ]
    return [(label, value) for label, value in rows if value]


def _with_date(number, date):
    number = cstr(number).strip()
    return f"{number}, {format_date(date)}" if number and date else number


def _join_links(doc, fieldname):
    """The documents that the items come from, each of them once."""
    return ", ".join(dict.fromkeys(row.get(fieldname) for row in doc.items if row.get(fieldname)))


def get_references(doc):
    """[(label, text)]: what a customer needs to match an invoice with their own papers."""
    due_date = doc.get("due_date")
    return [
        (label, value)
        for label, value in (
            (_("Customer's Order"), _with_date(doc.get("po_no"), doc.get("po_date"))),
            (_("Delivery Challan"), _join_links(doc, "delivery_note")),
            (
                _("Due Date"),
                format_date(due_date) if due_date and getdate(due_date) > getdate(doc.posting_date) else "",
            ),
        )
        if value
    ]


# ============================================================
# ITEMS AND TOTALS
# ============================================================


def _get_items(doc, use_net):
    packed = {}
    for row in doc.get("packed_items") or []:
        packed.setdefault(row.parent_detail_docname, []).append(row)
    rows = []
    for item in doc.items:
        description = get_item_description(item)
        name = get_name_beside_description(item)
        rows.append(
            frappe._dict(
                # The name stands above the description, unless that says it already.
                name=name or description,
                description=description if name else "",
                hs_code=(frappe.get_cached_value("Item", item.item_code, "custom_hs_code") or "")
                if item.item_code
                else "",
                qty=abs(flt(item.qty)),
                uom=item.uom,
                rate=flt(item.net_rate if use_net else item.rate),
                amount=flt(item.net_amount if use_net else item.amount),
                parts=[
                    frappe._dict(name=part.item_name or part.item_code, qty=abs(flt(part.qty)), uom=part.uom)
                    for part in packed.get(item.name, [])
                ],
                batches=_get_batches(item) if doc.doctype == "Delivery Note" else "",
            )
        )
    return rows


def get_name_beside_description(row):
    """The name of an item, "" if its description has it. FBR only gets the description."""
    name = cstr(row.item_name or row.item_code).strip()
    return "" if name.casefold() in get_item_description(row).casefold() else name


def _get_batches(item):
    """Serial and batch numbers. ERPNext keeps them in a bundle, or on the row if somebody typed them."""
    batches = [cstr(item.get("batch_no"))]
    serials = cstr(item.get("serial_no")).split("\n")
    if bundle := item.get("serial_and_batch_bundle"):
        entries = frappe.get_all(
            "Serial and Batch Entry",
            filters={"parent": bundle},
            fields=["serial_no", "batch_no"],
            order_by="idx",
        )
        batches += [cstr(entry.batch_no) for entry in entries]
        serials += [cstr(entry.serial_no) for entry in entries]
    parts = []
    for label, numbers in ((_("Batch"), batches), (_("Serial No"), serials)):
        numbers = dict.fromkeys(number.strip() for number in numbers if number.strip())
        if numbers:
            parts.append(f"{label}: {', '.join(numbers)}")
    return "; ".join(parts)


def _get_totals(doc):
    """`rows`: {label, amount, strong} from the total of the items to what is to be paid.

    The rows always add up. If the prices include tax, or if a discount was given on the total with
    tax, this only works with the net prices, and `use_net` is set.
    """
    taxes = [tax for tax in doc.get("taxes") or [] if tax.get("category") != "Valuation"]
    discount = flt(doc.get("discount_amount"))
    use_net = any(cint(tax.included_in_print_rate) for tax in taxes) or bool(
        discount and doc.get("apply_discount_on") != "Net Total"
    )
    rows = []

    def add(label, amount, strong=False):
        rows.append(frappe._dict(label=label, amount=flt(amount, 2), strong=strong))

    before_discount = flt(doc.net_total) if use_net else flt(doc.total)
    add(_("Total") if taxes or discount else _("Value"), before_discount)
    if not use_net and flt(doc.total - doc.net_total, 2):
        add(_("Discount"), flt(doc.net_total) - flt(doc.total))
        add(_("Value After Discount"), doc.net_total)
    for tax in taxes:
        amount = flt(tax.tax_amount_after_discount_amount) or flt(tax.tax_amount)
        if amount:
            sign = -1 if tax.get("add_deduct_tax") == "Deduct" else 1
            add(strip_html(cstr(tax.description or tax.account_head)), sign * amount)
    add(_("Grand Total ({0})").format(doc.currency), doc.grand_total, strong=True)
    to_pay = flt(doc.grand_total)
    if (rounded := flt(doc.get("rounded_total"))) and rounded != to_pay:
        to_pay = rounded
        add(_("Rounded Total"), rounded)
    if use_net and discount:
        add(_("Discount (already deducted)"), discount)
    if (advance := flt(doc.get("advance_paid"))) and doc.docstatus == 1:
        if doc.currency == doc.get("party_account_currency"):
            add(_("Paid in Advance"), -advance)
            add(_("Balance Due"), to_pay - advance)
    return frappe._dict(rows=rows, use_net=use_net)


# ============================================================
# PAYMENT
# ============================================================


def get_payment_info(doc):
    """How to pay, and when. Only the seller says so."""
    buying = doc.doctype == "Purchase Order"
    schedule = doc.get("payment_schedule") or []
    return frappe._dict(
        details="" if buying else cstr(get_company_field(doc.company, "custom_fbr_payment_details")).strip(),
        # A single date is on the document already.
        schedule=[
            frappe._dict(
                term=strip_html(cstr(row.description or row.payment_term)),
                due_date=format_date(row.due_date),
                amount=flt(row.payment_amount),
            )
            for row in schedule
        ]
        if len(schedule) > 1
        else [],
    )


def get_customer_balance(doc, customer):
    """(label, amount) of what the customer owes altogether, today. None if the Company does not want
    it on its prints."""
    if (
        doc.docstatus != 1
        or not customer
        or not cint(get_company_field(doc.company, "custom_fbr_print_customer_balance"))
    ):
        return None
    totals = frappe.get_all(
        "GL Entry",
        filters={
            "company": doc.company,
            "party_type": "Customer",
            "party": customer,
            "is_cancelled": 0,
            "posting_date": ["<=", nowdate()],
        },
        fields=[{"SUM": "debit", "as": "debit"}, {"SUM": "credit", "as": "credit"}],
        order_by=None,
    )[0]
    balance = flt(flt(totals.debit) - flt(totals.credit), 2)
    label = _("Your Credit Balance on {0}") if balance < 0 else _("Your Total Balance on {0}")
    return label.format(format_date(nowdate())), abs(balance)


def get_payment_data(doc):
    """What the print of a Payment Entry shows: a receipt for what came in, a voucher for what went out."""
    received = doc.payment_type == "Receive"
    company_currency = frappe.get_cached_value("Company", doc.company, "default_currency")
    # What the bank has moved: without the income tax that was withheld from a supplier.
    amount, currency = (
        (flt(doc.get("received_amount_after_tax")) or doc.received_amount, doc.paid_to_account_currency)
        if received
        else (flt(doc.get("paid_amount_after_tax")) or doc.paid_amount, doc.paid_from_account_currency)
    )
    transfer = doc.payment_type == "Internal Transfer"
    title = _get_payment_title(doc)
    name = doc.party_name or doc.party or ""
    numbers = get_tax_numbers(doc.party_type, doc.party)
    amount_text = f"{currency} {flt(amount):,.2f}"
    party_currency = doc.paid_from_account_currency if received else doc.paid_to_account_currency
    deductions = _get_deductions(doc)
    facts = [
        (_("No"), doc.name),
        (_("Date"), format_date(doc.posting_date)),
        (_("Mode of Payment"), _(doc.mode_of_payment) if doc.mode_of_payment else ""),
        (_("Cheque or Reference No"), _with_date(doc.reference_no, doc.reference_date)),
        # Which of our accounts it was is only of interest inside the Company.
        (_("Paid From"), "" if received else _get_account_name(doc.paid_from)),
        (_("Paid To"), _get_account_name(doc.paid_to) if transfer else ""),
    ]
    return frappe._dict(
        letterhead=get_letterhead(
            doc,
            [
                title,
                ("", get_notice(doc)),
                (_("No"), doc.name),
                (_("Date"), format_date(doc.posting_date)),
                ("", name),
                (_("Amount"), amount_text),
            ],
        ),
        title=title,
        notice=get_notice(doc),
        party_label="" if transfer else _("Received From") if received else _("Paid To"),
        party=frappe._dict(name=name, **numbers),
        facts=[(label, value) for label, value in facts if value],
        amount=amount_text,
        in_words=money_in_words(amount, currency),
        party_currency=party_currency,
        references=[
            frappe._dict(
                kind=_(row.reference_doctype),
                name=row.reference_name,
                bill_no=row.get("bill_no"),
                total=flt(row.total_amount),
                allocated=flt(row.allocated_amount),
            )
            for row in doc.get("references") or []
        ],
        unallocated=0 if transfer else flt(doc.unallocated_amount),
        # Only in one currency do these add up to what is settled.
        deductions=deductions if party_currency == currency == company_currency else [],
        paid=flt(amount),
        settled=flt(flt(amount) + sum(value for _label, value in deductions), 2),
        remarks=doc.remarks if cint(doc.get("custom_remarks")) else "",
        balance=get_customer_balance(doc, doc.party if doc.party_type == "Customer" else None),
        signature=get_signature_image(doc),
        signatures=[_("For {0}").format(doc.company)]
        if received
        else [_("Prepared By"), _("Approved By"), *([] if transfer else [_("Received By")])],
    )


def _get_deductions(doc):
    """[(label, amount)]: what was settled without money, such as tax that the customer has withheld.

    A cost on a payment that goes out is part of it, so it settles less.
    """
    sign = 1 if doc.payment_type == "Receive" else -1
    rows = [
        (strip_html(cstr(row.get("description"))) or _get_account_name(row.account), sign * flt(row.amount))
        for row in doc.get("deductions") or []
        if flt(row.amount) and not cint(row.get("is_exchange_gain_loss"))
    ]
    rows += [
        (
            _get_account_name(tax.account_head) or strip_html(cstr(tax.description)),
            flt(tax.base_tax_amount) * (1 if tax.add_deduct_tax == "Deduct" else -1),
        )
        for tax in doc.get("taxes") or []
        if flt(tax.base_tax_amount)
    ]
    return rows


def _get_payment_title(doc):
    if doc.get("print_heading"):
        return _(doc.print_heading)
    return {
        "Receive": _("PAYMENT RECEIPT"),
        "Pay": _("PAYMENT VOUCHER"),
        "Internal Transfer": _("TRANSFER VOUCHER"),
    }[doc.payment_type]


def _get_account_name(account):
    return cstr(frappe.get_cached_value("Account", account, "account_name")) if account else ""


def _get_signature_labels(doc):
    """The last one is for the Company, above which its signature is printed."""
    ours = _("For {0}").format(doc.company)
    return {
        "Quotation": [ours],
        "Sales Order": [_("Accepted by the Customer"), ours],
        "Purchase Order": [_("Confirmed by the Supplier"), ours],
        "Delivery Note": [_("Received By (Name, CNIC, Signature)"), _("Driver"), ours],
    }[doc.doctype]
