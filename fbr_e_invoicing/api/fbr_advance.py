"""Advance receipt invoices, rule 160 of the Sales Tax Rules as replaced by SRO 2063(I)/2026.

Every advance payment gets its own advance receipt invoice, taxed when the money is
received. The invoice for the supply itself refers to them and is taxed only on what
is left.

In ERPNext an advance receipt invoice is a Sales Invoice over the paid share of a Sales
Order. Its value waits in a liability account. The final invoice bills the full supply
and takes the advance off with "Actual" tax rows: the value goes from the liability
account to income, the tax on it is not charged twice.

FBR's API (v1.12) has no document type for these invoices, so they are reported as Sale
Invoice: the rules treat them as tax invoices for the month the money came in.
"""

from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import cint, cstr, flt, get_link_to_form, nowdate, strip_html

from fbr_e_invoicing.api.fbr_retail_price import ON_NET_TOTAL, ON_RETAIL_PRICE
from fbr_e_invoicing.api.fbr_status import get_invoice, get_invoice_number
from fbr_e_invoicing.utils import get_company_field, is_fbr_enabled

TOLERANCE = 0.01
ACCOUNT_FIELD = "custom_fbr_advance_account"
# FBR gets four decimals. The tax on expensive goods would show the difference.
QUANTITY_PRECISION = 9


# ============================================================
# FROM A PAYMENT TO ITS ADVANCE RECEIPT INVOICE
# ============================================================


@frappe.whitelist()
def make_advance_receipt_invoice(source_name: str, target_doc: str | None = None):
    """Draft advance receipt invoice of a Payment Entry, for its next Sales Order."""
    payment = frappe.get_doc("Payment Entry", source_name)
    payment.check_permission("read")
    frappe.has_permission("Sales Invoice", "create", throw=True)

    advance = _get_next_advance(payment, (frappe.flags.args or {}).get("sales_order"))
    order = frappe.get_doc("Sales Order", advance.sales_order)
    order.check_permission("read")
    account = get_company_field(payment.company, ACCOUNT_FIELD) or frappe.get_cached_value(
        "Company", payment.company, "default_deferred_revenue_account"
    )
    if not account:
        frappe.throw(
            _("On the FBR tab of Company {0}, set the Advance Receipt Invoice Account.").format(
                payment.company
            )
        )

    share = _get_paid_share(payment, order, advance.amount)
    doc = _map_order(order, share, account)
    doc.custom_fbr_advance_payment = payment.name
    # ERPNext's rounding evens out what the split leaves over on whole amounts.
    doc.disable_rounded_total = cint(not flt(advance.amount, 2).is_integer())
    doc.run_method("set_missing_values")
    doc.run_method("calculate_taxes_and_totals")
    _allocate_payment(doc, payment, advance)
    return doc


def _get_next_advance(payment, sales_order=None):
    if payment.docstatus != 1 or payment.payment_type != "Receive" or payment.party_type != "Customer":
        frappe.throw(_("Choose a submitted payment received from a customer."))

    for row in payment.references:
        if row.reference_doctype == "Sales Order" and flt(row.allocated_amount) > 0:
            if sales_order in (None, "", row.reference_name):
                return frappe._dict(
                    sales_order=row.reference_name,
                    amount=flt(row.allocated_amount),
                    reference_row=row.name,
                )

    if flt(payment.unallocated_amount) <= 0:
        frappe.throw(_("Nothing of this payment is left as an advance."))
    if not sales_order:
        frappe.throw(_("Choose the Sales Order this advance was paid for."))
    order = frappe.db.get_value(
        "Sales Order", sales_order, ["customer", "company", "docstatus"], as_dict=True
    )
    if not order or (order.customer, order.company, order.docstatus) != (
        payment.party,
        payment.company,
        1,
    ):
        frappe.throw(_("Sales Order {0} is not a submitted order of this customer.").format(sales_order))
    return frappe._dict(sales_order=sales_order, amount=flt(payment.unallocated_amount), reference_row=None)


def _get_paid_share(payment, order, amount):
    if payment.paid_from_account_currency == order.currency:
        total = flt(order.rounded_total) or flt(order.grand_total)
    elif payment.paid_from_account_currency == order.company_currency:
        total = flt(order.base_rounded_total) or flt(order.base_grand_total)
    else:
        frappe.throw(_("The currencies of the payment and the Sales Order do not match."))
    if not total:
        frappe.throw(_("Sales Order {0} has no value.").format(order.name))
    if amount > total + 1:
        frappe.throw(
            _("The advance of {0} is more than the total of Sales Order {1}.").format(amount, order.name)
        )
    return min(amount / total, 1.0)


def _map_order(order, share, account):
    doc = frappe.new_doc("Sales Invoice")
    for fieldname in (
        "customer",
        "company",
        "currency",
        "conversion_rate",
        "selling_price_list",
        "price_list_currency",
        "plc_conversion_rate",
        "tax_category",
        "customer_address",
        "contact_person",
        "shipping_address_name",
        "company_address",
        "project",
        "cost_center",
        "po_no",
        "po_date",
    ):
        doc.set(fieldname, order.get(fieldname))
    doc.update(
        {
            "custom_fbr_is_advance": 1,
            "custom_submit_to_fbr": 1,
            "custom_province": frappe.get_cached_value("Company", order.company, "custom_province"),
            "posting_date": nowdate(),
            "due_date": nowdate(),
            "ignore_pricing_rule": 1,
            "update_stock": 0,
        }
    )

    for row in order.items:
        if not flt(row.net_amount):
            continue
        hs_code, sale_type = frappe.get_cached_value(
            "Item", row.item_code, ["custom_hs_code", "custom_sale_type"]
        )
        # No Item Code: nothing is delivered or sold yet. `custom_fbr_advance_item`
        # tells FBR what the advance is for.
        doc.append(
            "items",
            {
                "item_name": row.item_name,
                "description": _("Advance receipt: {0}").format(
                    strip_html(cstr(row.description or row.item_name))
                ),
                "qty": 1,
                "uom": row.uom,
                "stock_uom": row.stock_uom,
                "conversion_factor": flt(row.conversion_factor) or 1,
                "rate": flt(flt(row.net_amount) * share, 2),
                "income_account": account,
                "cost_center": row.get("cost_center")
                or order.get("cost_center")
                or frappe.get_cached_value("Company", order.company, "cost_center"),
                "item_tax_template": row.item_tax_template,
                "item_tax_rate": row.item_tax_rate,
                "sales_order": order.name,
                "project": row.get("project"),
                "custom_hs_code": hs_code,
                "custom_sale_type": sale_type,
                "custom_fbr_advance_item": row.item_code,
                "custom_fbr_advance_qty": flt(flt(row.qty) * share, QUANTITY_PRECISION),
            },
        )

    for tax in order.taxes:
        row = {
            "charge_type": tax.charge_type,
            "account_head": tax.account_head,
            "description": tax.description,
            "cost_center": tax.cost_center,
        }
        if tax.charge_type in (
            ON_NET_TOTAL,
            ON_RETAIL_PRICE,
            "On Previous Row Amount",
            "On Previous Row Total",
        ):
            row.update(rate=tax.rate, row_id=tax.row_id)
        else:
            row.update(
                charge_type="Actual",
                tax_amount=flt(flt(tax.tax_amount_after_discount_amount) * share, 2),
            )
        doc.append("taxes", row)
    return doc


def _allocate_payment(doc, payment, advance):
    doc.set_advances()
    rows = [
        row
        for row in doc.advances
        if row.reference_name == payment.name and cstr(row.reference_row) == cstr(advance.reference_row)
    ]
    doc.set("advances", [])
    for row in rows[:1]:
        row.allocated_amount = min(flt(row.advance_amount), flt(doc.rounded_total) or flt(doc.grand_total))
        doc.append("advances", row)
    doc.run_method("calculate_taxes_and_totals")


def show_whether_fbr_is_used(doc, method=None):
    """`onload` of Payment Entry: other Companies need no advance receipt invoices."""
    doc.set_onload("uses_fbr", is_fbr_enabled(doc.company))


def remind_about_advance(doc, method=None):
    """The invoice is due when the money comes in, not when the goods go out."""
    if (
        doc.payment_type == "Receive"
        and doc.party_type == "Customer"
        and is_fbr_enabled(doc.company)
        and any(row.reference_doctype == "Sales Order" for row in doc.references)
    ):
        frappe.msgprint(
            _(
                "This is an advance payment. Issue its invoice now with Create > Advance "
                "Receipt Invoice (rule 160, Sales Tax Rules)."
            ),
            title=_("FBR"),
            indicator="blue",
        )


# ============================================================
# TAKING ADVANCES OFF THE FINAL INVOICE
# ============================================================


def apply_advances(doc, method=None):
    """before_validate: take advance receipt invoices off this one, so ERPNext calculates
    the totals, payment schedule and ledger entries with them."""
    if cint(doc.get("custom_fbr_is_advance")):
        _prepare_advance_receipt_invoice(doc)
        return

    had_rows = any(cint(tax.get("custom_fbr_advance_row")) for tax in doc.taxes)
    doc.set("taxes", [tax for tax in doc.taxes if not cint(tax.get("custom_fbr_advance_row"))])
    # ERPNext tells the rows apart by their number, and gives a new one the length of the table.
    for number, tax in enumerate(doc.taxes, 1):
        tax.idx = number
    for item in doc.items:
        item.custom_fbr_advance_value = 0

    if cint(doc.is_return):
        _take_over_from_original(doc)
    elif doc.is_new() and not doc.custom_fbr_advances and is_fbr_enabled(doc.company):
        _find_advances_of_orders(doc)
    if not doc.custom_fbr_advances:
        if had_rows:
            doc.calculate_taxes_and_totals()
        return

    doc.calculate_taxes_and_totals()
    _complete_adjustments(doc)
    _spread_over_items(doc)
    _append_deductions(doc)


def _prepare_advance_receipt_invoice(doc):
    if not cint(doc.is_return):
        doc.custom_fbr_previous_advance = _get_previous_advance(doc)
        return
    originals = {
        row.name: row
        for row in frappe.get_all(
            "Sales Invoice Item",
            filters={"parent": doc.return_against},
            fields=["name", "net_amount", "custom_fbr_advance_qty"],
        )
    }
    for item in doc.items:
        original = originals.get(item.sales_invoice_item)
        if original and flt(original.net_amount):
            item.custom_fbr_advance_qty = flt(
                original.custom_fbr_advance_qty * abs(flt(item.qty) * flt(item.rate) / original.net_amount),
                QUANTITY_PRECISION,
            )


def _get_previous_advance(doc):
    """The advance receipt invoice before this one for the same order, rule 160(2)."""
    orders = _get_orders(doc)
    if not orders:
        return None
    si, item = frappe.qb.DocType("Sales Invoice"), frappe.qb.DocType("Sales Invoice Item")
    rows = (
        frappe.qb.from_(si)
        .inner_join(item)
        .on(item.parent == si.name)
        .select(si.name)
        .where(item.sales_order.isin(orders))
        .where((si.custom_fbr_is_advance == 1) & (si.is_return == 0) & (si.docstatus == 1))
        .where(si.name != cstr(doc.name))
        .orderby(si.posting_date, order=frappe.qb.desc)
        .orderby(si.creation, order=frappe.qb.desc)
        .limit(1)
        .run()
    )
    return rows[0][0] if rows else None


def _get_orders(doc):
    return sorted({item.sales_order for item in doc.items if item.get("sales_order")})


def _get_advances_of_orders(doc):
    """Open advance receipt invoices of this invoice's orders, oldest first."""
    orders = _get_orders(doc)
    if not orders:
        return {}
    names = frappe.get_all(
        "Sales Invoice Item",
        filters={
            "sales_order": ["in", orders],
            "custom_fbr_advance_item": ["is", "set"],
            "docstatus": 1,
        },
        pluck="parent",
        distinct=True,
    )
    names = frappe.get_all(
        "Sales Invoice",
        filters={
            "name": ["in", names or [""]],
            "custom_fbr_is_advance": 1,
            "is_return": 0,
            "customer": doc.customer,
            "currency": doc.currency,
        },
        order_by="posting_date, creation",
        pluck="name",
    )
    open_values = get_open_values(names, exclude=doc.name)
    return {
        key: open_values[key]
        for name in names
        for key in open_values
        if key[0] == name and open_values[key] > TOLERANCE
    }


def get_open_values(invoices, exclude=None, lock=False):
    """{(advance receipt invoice, item): value not yet taken off or credited}.

    `lock`: as it is this moment, and nobody else can change it before this transaction ends.
    """
    values = defaultdict(float)
    if not invoices:
        return values

    def read(doctype, filters, fields):
        return frappe.db.get_values(doctype, filters, fields, as_dict=True, order_by=None, for_update=lock)

    credit_notes = {
        row.name: row.return_against
        for row in read(
            "Sales Invoice",
            {"return_against": ["in", invoices], "docstatus": 1, "name": ["!=", cstr(exclude)]},
            ["name", "return_against"],
        )
    }
    for row in read(
        "Sales Invoice Item",
        {"parent": ["in", [*invoices, *credit_notes]], "docstatus": 1},
        ["parent", "custom_fbr_advance_item", "net_amount"],
    ):
        invoice = credit_notes.get(row.parent, row.parent)
        values[(invoice, row.custom_fbr_advance_item)] += flt(row.net_amount)
    for row in read(
        "FBR Advance Adjustment",
        {"advance_invoice": ["in", invoices], "docstatus": 1, "parent": ["!=", cstr(exclude)]},
        ["advance_invoice", "item_code", "value"],
    ):
        values[(row.advance_invoice, row.item_code)] -= flt(row.value)
    return values


def _find_advances_of_orders(doc):
    advances = _get_advances_of_orders(doc)
    if not advances:
        return
    for advance_invoice, item_code in advances:
        doc.append(
            "custom_fbr_advances",
            {"advance_invoice": advance_invoice, "item_code": item_code},
        )


def _take_over_from_original(doc):
    """A return gives back the same share of the advances as of the items."""
    doc.set("custom_fbr_advances", [])
    if not doc.return_against:
        return
    originals = {
        row.name: row
        for row in frappe.get_all(
            "Sales Invoice Item",
            filters={"parent": doc.return_against, "custom_fbr_advance_value": [">", 0]},
            fields=["name", "item_code", "net_amount", "custom_fbr_advance_value"],
        )
    }
    if not originals:
        return
    doc.calculate_taxes_and_totals()
    wanted, original_values = defaultdict(float), defaultdict(float)
    for row in originals.values():
        original_values[row.item_code] += flt(row.custom_fbr_advance_value)
    for item in doc.items:
        if row := originals.get(item.sales_invoice_item):
            wanted[item.item_code] += (
                flt(row.custom_fbr_advance_value) * flt(item.net_amount) / flt(row.net_amount)
            )
    for row in frappe.get_all(
        "FBR Advance Adjustment",
        filters={"parent": doc.return_against},
        fields=["advance_invoice", "item_code", "value"],
        order_by="idx",
    ):
        share = flt(row.value) / (original_values[row.item_code] or 1)
        value = flt(wanted[row.item_code] * share, 2)
        if value:
            doc.append("custom_fbr_advances", {**row, "value": value})


def _complete_adjustments(doc):
    """Fill in the item and value of rows where only the advance receipt invoice is given."""
    if cint(doc.is_return):
        return
    open_values = get_open_values(
        list({row.advance_invoice for row in doc.custom_fbr_advances if row.advance_invoice}),
        exclude=doc.name,
    )
    left_on_items = defaultdict(float)
    for item in doc.items:
        left_on_items[item.item_code] += flt(item.net_amount)

    rows = []
    for row in doc.custom_fbr_advances:
        items = (
            [row.item_code]
            if row.item_code
            else [item_code for invoice, item_code in open_values if invoice == row.advance_invoice]
        )
        for item_code in items:
            available = flt(open_values[(row.advance_invoice, item_code)], 2)
            value = (flt(row.value, 2) if row.item_code else 0) or available
            value = flt(min(value, left_on_items[item_code]), 2)
            if value > 0:
                rows.append({"advance_invoice": row.advance_invoice, "item_code": item_code, "value": value})
                left_on_items[item_code] -= value
                open_values[(row.advance_invoice, item_code)] -= value
    doc.set("custom_fbr_advances", rows)


def _spread_over_items(doc):
    """Note on every item how much of its value was already invoiced."""
    sign = -1 if cint(doc.is_return) else 1
    for row in doc.custom_fbr_advances:
        left = flt(row.value) * sign
        for item in doc.items:
            if left <= 0 or item.item_code != row.item_code:
                continue
            free = (flt(item.net_amount) - flt(item.custom_fbr_advance_value)) * sign
            taken = min(left, max(free, 0))
            item.custom_fbr_advance_value = flt(flt(item.custom_fbr_advance_value) + taken * sign, 2)
            left -= taken
        if left > TOLERANCE:
            frappe.throw(
                _(
                    "Advance receipt invoice {0}: {1} of its value for item {2} does not fit on "
                    "this invoice. Lower the value on the FBR tab."
                ).format(row.advance_invoice, flt(left, 2), row.item_code or "-")
            )


def _append_deductions(doc):
    from fbr_e_invoicing.api.fbr_tax import (
        NOT_REPORTED,
        classify_tax_account,
        iter_tax_details,
        name_rows,
    )

    if not doc.custom_fbr_advances:
        return
    name_rows(doc)
    # What ERPNext withholds or collects, it calculates on what is left.
    accounts = {
        tax.name: tax.account_head for tax in doc.taxes if not cint(tax.get("is_tax_withholding_account"))
    }
    charges = {account for account in accounts.values() if classify_tax_account(account) == NOT_REPORTED}
    shares = {item.name: get_advance_share(item) for item in doc.items}
    # {account: {item row name: amount}}
    taxes = defaultdict(lambda: defaultdict(float))
    for item_name, tax_name, _rate, amount in iter_tax_details(doc):
        if account := accounts.get(tax_name):
            # The law wants the rate of today for what is left. Other charges are no matter of rates.
            share = 1 if account in charges else shares.get(item_name, 0)
            taxes[account][item_name] += amount * share / (flt(doc.conversion_rate) or 1)
    for account in charges & set(taxes):
        _limit_to_invoiced(doc, account, taxes[account])

    taken = defaultdict(float)
    for item in doc.items:
        taken[item.item_code] += flt(item.custom_fbr_advance_value)
    values, invoices = defaultdict(lambda: defaultdict(float)), []
    for row in doc.custom_fbr_advances:
        account = frappe.db.get_value(
            "Sales Invoice Item",
            {"parent": row.advance_invoice, "custom_fbr_advance_item": row.item_code},
            "income_account",
        )
        for item in doc.items:
            if item.item_code == row.item_code and taken[item.item_code]:
                values[account][item.name] += (
                    flt(row.value) * flt(item.custom_fbr_advance_value) / taken[item.item_code]
                )
        if row.advance_invoice not in invoices:
            invoices.append(row.advance_invoice)

    names = ", ".join(invoices)
    for deductions, label in (
        (values, _("Less value invoiced on advance receipt: {0}")),
        (taxes, _("Less {1} invoiced on advance receipt: {0}")),
    ):
        for account, amounts in deductions.items():
            account_name = frappe.get_cached_value("Account", account, "account_name")
            _append_deduction(doc, account, label.format(names, account_name), amounts)


def _limit_to_invoiced(doc, account, amounts):
    """Freight and the like: take off what the advance receipt invoices really charged, and what
    no other invoice has taken off yet. Some of it may only have been added to this invoice."""
    here = sum(amounts.values())
    if cint(doc.is_return):
        charged, taken = _get_charges([doc.return_against], account)
        share = abs(taken / charged) if charged else 0
    else:
        invoices = [row.advance_invoice for row in doc.custom_fbr_advances]
        charged, _taken = _get_charges(invoices, account)
        others = frappe.get_all(
            "FBR Advance Adjustment",
            filters={"advance_invoice": ["in", invoices], "docstatus": 1, "parent": ["!=", cstr(doc.name)]},
            pluck="parent",
            distinct=True,
        )
        # Credit notes of the advance receipt invoices give a part back.
        notes = frappe.get_all(
            "Sales Invoice", filters={"return_against": ["in", invoices], "docstatus": 1}, pluck="name"
        )
        still_open = charged + _get_charges(notes, account)[0] + _get_charges(others, account)[1]
        share = min(max(still_open, 0) / here, 1) if here > 0 else 0
    for item_name in amounts:
        amounts[item_name] *= share


def _get_charges(invoices, account):
    """(what these invoices charge on an account, what they take off as invoiced in advance)."""
    totals = [0.0, 0.0]
    for row in frappe.get_all(
        "Sales Taxes and Charges",
        filters={"parenttype": "Sales Invoice", "parent": ["in", invoices or [""]], "account_head": account},
        fields=["custom_fbr_advance_row", "tax_amount_after_discount_amount"],
    ):
        totals[cint(row.custom_fbr_advance_row)] += flt(row.tax_amount_after_discount_amount)
    return totals


def _append_deduction(doc, account, description, amounts):
    """Add a tax row that takes `amounts` ({item row name: amount}) off the invoice."""
    total = flt(sum(amounts.values()), 2)
    if not total:
        return
    tax = doc.append(
        "taxes",
        {
            "charge_type": "Actual",
            "account_head": account,
            "description": description,
            "tax_amount": -total,
            "cost_center": doc.cost_center or frappe.get_cached_value("Company", doc.company, "cost_center"),
            # This row has no rate. Without the flag ERPNext would copy that to the items
            # as 0% for the same tax account.
            "set_by_item_tax_template": 1,
            # ERPNext spreads an "Actual" row by net amount over all items and refuses the
            # invoice if some of them are at 0%. The split is known here, so give it.
            "dont_recompute_tax": 1,
            "custom_fbr_advance_row": 1,
        },
    )

    if not doc.get("_item_wise_tax_details"):
        doc._item_wise_tax_details = []
    conversion_rate = flt(doc.conversion_rate) or 1
    items = [item for item in doc.items if amounts.get(item.name)]
    left = flt(total * conversion_rate, 2)
    for item in items:
        amount = left if item is items[-1] else flt(amounts[item.name] * conversion_rate, 2)
        left -= amount
        doc._item_wise_tax_details.append(
            frappe._dict(
                item=item,
                tax=tax,
                rate=0,
                amount=-flt(amount, 2),
                taxable_amount=-flt(flt(item.custom_fbr_advance_value) * conversion_rate, 2),
            )
        )


def validate_advances(doc, method=None):
    """validate: an advance can be taken off or credited only once."""
    if cint(doc.get("custom_fbr_is_advance")):
        if cint(doc.is_return) and doc.return_against:
            open_values = get_open_values([doc.return_against], exclude=doc.name, lock=doc.docstatus == 1)
            for item in doc.items:
                key = (doc.return_against, item.custom_fbr_advance_item)
                open_values[key] += flt(item.net_amount)
                if open_values[key] < -TOLERANCE:
                    frappe.throw(
                        _("Row {0}: this value of {1} was already taken off an invoice or credited.").format(
                            item.idx, doc.return_against
                        )
                    )
        return
    if not doc.get("custom_fbr_advances"):
        return

    invoices = sorted({row.advance_invoice for row in doc.custom_fbr_advances})
    if doc.docstatus == 1:
        # Two invoices submitted at once must not both take off the same advance.
        frappe.db.get_values("Sales Invoice", {"name": ["in", invoices]}, "name", for_update=True)
    for invoice in frappe.get_all(
        "Sales Invoice",
        filters={"name": ["in", invoices]},
        fields=["name", "docstatus", "customer", "company", "currency", "custom_fbr_is_advance"],
    ):
        if (
            invoice.docstatus != 1
            or not cint(invoice.custom_fbr_is_advance)
            or (invoice.customer, invoice.company, invoice.currency)
            != (doc.customer, doc.company, doc.currency)
        ):
            frappe.throw(
                _(
                    "{0} is not a submitted advance receipt invoice for the same customer, "
                    "company and currency."
                ).format(get_link_to_form("Sales Invoice", invoice.name))
            )
    if cint(doc.is_return):
        return

    open_values = get_open_values(invoices, exclude=doc.name, lock=doc.docstatus == 1)
    for row in doc.custom_fbr_advances:
        key = (row.advance_invoice, row.item_code)
        open_values[key] -= flt(row.value)
        if flt(row.value) <= 0 or open_values[key] < -TOLERANCE:
            frappe.throw(
                _("Advance receipt invoice {0} has only {1} left for item {2}.").format(
                    row.advance_invoice,
                    flt(max(open_values[key] + flt(row.value), 0), 2),
                    row.item_code,
                )
            )


def warn_about_unused_advances(doc, method=None):
    """before_submit: tax on an advance must not be charged a second time."""
    if cint(doc.get("custom_fbr_is_advance")) or cint(doc.is_return) or not is_fbr_enabled(doc.company):
        return
    used = {(row.advance_invoice, row.item_code) for row in doc.get("custom_fbr_advances") or []}
    items = {item.item_code for item in doc.items}
    unused = {key[0] for key in _get_advances_of_orders(doc) if key not in used and key[1] in items}
    if unused:
        frappe.msgprint(
            _("These advance receipt invoices are not taken off this invoice: {0}").format(
                ", ".join(get_link_to_form("Sales Invoice", name) for name in sorted(unused))
            ),
            title=_("FBR"),
            indicator="orange",
        )


def get_advances_without_invoice(company, from_date, to_date):
    """Payments on Sales Orders that no advance receipt invoice has taken up yet."""
    if not frappe.has_permission("Payment Entry", "read"):
        return []
    payments = {
        row.name: row
        for row in frappe.get_list(
            "Payment Entry",
            filters={
                "company": company,
                "docstatus": 1,
                "payment_type": "Receive",
                "party_type": "Customer",
                "posting_date": ["between", [from_date, to_date]],
            },
            fields=["name", "company", "posting_date", "party", "source_exchange_rate"],
        )
    }
    amounts = defaultdict(float)
    for row in frappe.get_all(
        "Payment Entry Reference",
        filters={
            "parent": ["in", list(payments) or [""]],
            "reference_doctype": "Sales Order",
            "allocated_amount": [">", 0],
        },
        fields=["parent", "allocated_amount"],
    ):
        amounts[row.parent] += flt(row.allocated_amount)
    return [
        frappe._dict(payments[name], amount=flt(amount * (flt(payments[name].source_exchange_rate) or 1), 2))
        for name, amount in amounts.items()
    ]


# ============================================================
# WHAT FBR AND THE PRINT NEED TO KNOW
# ============================================================


def get_advance_share(item):
    """Part of an item's value that advance receipt invoices already covered, 0 to 1."""
    value = flt(item.get("custom_fbr_advance_value"))
    if not value or not flt(item.net_amount):
        return 0.0
    share = value / flt(item.net_amount)
    return 1.0 if abs(flt(item.net_amount) - value) < TOLERANCE else share


def is_covered_by_advances(doc):
    """True if nothing is left to report: FBR rejects invoices without a value."""
    return bool(doc.get("custom_fbr_advances")) and all(
        get_advance_share(item) == 1 for item in doc.items if flt(item.net_amount)
    )


def get_unreported_advance(doc):
    """An advance receipt invoice of `doc` that FBR has not accepted yet."""
    for name in {row.advance_invoice for row in doc.get("custom_fbr_advances") or []}:
        if not get_invoice_number(get_invoice("Sales Invoice", name) or {}):
            return name
    return None


def get_advance_print_details(doc):
    """The links between the documents of one supply, rule 160(2), (3) and (6)."""
    fields = ["name", "posting_date", "custom_fbr_invoice_number"]
    if cint(doc.get("custom_fbr_is_advance")):
        chain, name = [], doc.get("custom_fbr_previous_advance")
        while name and name not in [row.name for row in chain]:
            row = frappe.db.get_value(
                "Sales Invoice", name, [*fields, "custom_fbr_previous_advance"], as_dict=True
            )
            if not row:
                break
            chain.append(row)
            name = row.custom_fbr_previous_advance
        payment = doc.get("custom_fbr_advance_payment")
        return frappe._dict(
            payment=payment,
            payment_date=payment and frappe.db.get_value("Payment Entry", payment, "posting_date"),
            orders=_get_orders(doc),
            previous=chain,
            adjusted=[],
        )

    values = defaultdict(float)
    for row in doc.get("custom_fbr_advances") or []:
        values[row.advance_invoice] += abs(flt(row.value)) * (flt(doc.conversion_rate) or 1)
    adjusted = []
    for name, value in values.items():
        row = frappe.db.get_value("Sales Invoice", name, fields, as_dict=True)
        adjusted.append(frappe._dict(row, value=flt(value, 2)))
    return frappe._dict(adjusted=adjusted, previous=[], orders=[])
