"""Goods Declarations: what the customs have cleared.

The sales tax on imports is paid at the customs and not to the supplier, so no invoice has it. The return
takes it from the declarations: rows 3 and 4, and Annex-B. Annex-D lists those for exports.
"""

from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import cint, create_batch, cstr, flt, get_link_to_form

from fbr_e_invoicing.api.fbr_withheld_sales_tax import LAST_CHAPTER_OF_GOODS
from fbr_e_invoicing.pakistan_tax_setup import get_or_create_account

DECLARATION = "FBR Goods Declaration"
DECLARED_ITEM = "FBR Goods Declaration Item"
DECLARED_INVOICE = "FBR Goods Declaration Invoice"
IMPORT, EXPORT = "Import", "Export"
INVOICE_TYPES = {IMPORT: "Purchase Invoice", EXPORT: "Sales Invoice"}
STANDARD_RATE = 18
BATCH_SIZE = 500

# The field of each account and the one of `tax_accounts.json` that a first declaration creates for it.
ACCOUNTS = {
    "sales_tax_account": "Sales Tax on Imports",
    "additional_sales_tax_account": "Value Addition Tax on Imports",
    "income_tax_account": "Income Tax Paid on Imports",
    "duty_account": "Customs Duties",
}
ITEM_FIELDS = (
    "item_code",
    "description",
    "hs_code",
    "is_fixed_asset",
    "qty",
    "uom",
    "value",
    "short_shipped",
    "customs_duties",
    "fed",
    "taxable_value",
    "sales_tax_rate",
    "sales_tax",
    "additional_sales_tax",
    "income_tax",
)


# ============================================================
# WHAT IS DECLARED
# ============================================================


def get_declared_items(company, from_date, to_date, direction, ignore_permissions=False):
    """The rows of the submitted declarations of a period, each with what the declaration itself says."""
    declarations = {
        row.name: row
        for row in frappe.get_list(
            DECLARATION,
            filters={
                "company": company,
                "direction": direction,
                "docstatus": 1,
                "posting_date": ["between", [from_date, to_date]],
            },
            fields=[
                "name",
                "company",
                "posting_date",
                "gd_no",
                "gd_date",
                "gd_type",
                "collectorate",
                "cash_no",
                "cash_date",
                "consignment_no",
                "consignment_date",
            ],
            order_by="posting_date asc, name asc",
            ignore_permissions=ignore_permissions,
        )
    }
    items = defaultdict(list)
    for batch in create_batch(list(declarations), BATCH_SIZE):
        for row in frappe.get_all(
            DECLARED_ITEM,
            filters={"parenttype": DECLARATION, "parent": ["in", batch]},
            fields=["parent", *ITEM_FIELDS],
            order_by="parent asc, idx asc",
        ):
            items[row.parent].append(row)
    return [
        frappe._dict(row, declaration=name, **{key: value for key, value in doc.items() if key != "name"})
        for name, doc in declarations.items()
        for row in items[name]
    ]


def get_declarations_of(doctype, names, include_drafts=False):
    """{invoice: [declarations]}"""
    declaration, invoice = frappe.qb.DocType(DECLARATION), frappe.qb.DocType(DECLARED_INVOICE)
    found = defaultdict(list)
    for batch in create_batch(list(names), BATCH_SIZE):
        rows = (
            frappe.qb.from_(invoice)
            .join(declaration)
            .on(declaration.name == invoice.parent)
            .select(invoice.invoice, declaration.name)
            .where((invoice.invoice_type == doctype) & invoice.invoice.isin(batch))
            .where(declaration.docstatus.isin([0, 1] if include_drafts else [1]))
            .orderby(declaration.name)
        ).run()
        for name, parent in rows:
            found[name].append(parent)
    return found


def get_abroad(doctype, documents):
    """The names of the invoices or delivery notes with which goods leave the country. A declaration for
    the export proves it. Otherwise the address says where they go to, or without one, another currency."""
    declared = _get_declared_exports(doctype, documents)
    addresses = {
        address
        for document in documents
        for address in (document.shipping_address_name, document.customer_address)
        if address
    }
    countries = {}
    for batch in create_batch(sorted(addresses), BATCH_SIZE):
        rows = frappe.get_all("Address", filters={"name": ["in", batch]}, fields=["name", "country"])
        countries.update({row.name: row.country for row in rows if row.country})

    def is_abroad(document):
        if document.name in declared:
            return True
        for address in (document.shipping_address_name, document.customer_address):
            if address in countries:
                return countries[address] != "Pakistan"
        return document.currency != frappe.get_cached_value("Company", document.company, "default_currency")

    return {document.name for document in documents if is_abroad(document)}


def _get_declared_exports(doctype, documents):
    """Those that a declaration names. It also counts for the return of the goods and the delivery note."""
    names = {document.name for document in documents}
    if doctype == "Sales Invoice":
        invoices = {document.name: document.name for document in documents}
        invoices.update(
            {
                document.name: document.return_against
                for document in documents
                if document.get("return_against")
            }
        )
    elif doctype == "Delivery Note":
        invoices = dict(
            frappe.get_all(
                "Sales Invoice Item",
                filters={"delivery_note": ["in", sorted(names)], "docstatus": 1},
                fields=["delivery_note", "parent"],
                as_list=True,
            )
        )
    else:
        return set()
    declared = get_declarations_of("Sales Invoice", sorted(set(invoices.values())))
    return {name for name, invoice in invoices.items() if invoice in declared}


def is_goods(item_code):
    """Services from abroad do not pass the customs."""
    item = item_code and frappe.get_cached_value(
        "Item", item_code, ["custom_hs_code", "is_stock_item", "is_fixed_asset"], as_dict=True
    )
    if not item:
        return False
    if chapter := cint(cstr(item.custom_hs_code)[:2]):
        return chapter <= LAST_CHAPTER_OF_GOODS
    return bool(cint(item.is_stock_item) or cint(item.is_fixed_asset))


def get_undeclared_imports(purchases):
    """Those of the invoices from `get_purchases` for goods from abroad that no declaration names."""
    imported = [row.name for row in purchases if row.imported and not cint(row.is_return)]
    return _keep_undeclared("Purchase Invoice", imported)


def get_undeclared_exports(company, from_date, to_date, ignore_permissions=False):
    """The same for the invoices to customers abroad."""
    from fbr_e_invoicing.fbr_e_invoicing.report.fbr_sales_tax_report.fbr_sales_tax_report import (
        get_export_invoices,
    )

    exported = get_export_invoices(company, from_date, to_date, ignore_permissions)
    return _keep_undeclared("Sales Invoice", exported)


def _keep_undeclared(doctype, names):
    declared = get_declarations_of(doctype, names)
    names = [name for name in names if name not in declared]
    with_goods = set()
    for batch in create_batch(names, BATCH_SIZE):
        with_goods.update(
            row.parent
            for row in frappe.get_all(
                f"{doctype} Item",
                filters={"parent": ["in", batch], "parenttype": doctype},
                fields=["parent", "item_code"],
            )
            if is_goods(row.item_code)
        )
    return [name for name in names if name in with_goods]


# ============================================================
# FROM AN INVOICE
# ============================================================


@frappe.whitelist()
def get_goods(direction: str, invoices: str | list):
    """Rows for the goods of these invoices. The customs may see their value in another way."""
    doctype = INVOICE_TYPES.get(direction)
    if not doctype:
        frappe.throw(_("Choose whether the declaration is for an import or an export."))
    rows = []
    for name in frappe.parse_json(invoices):
        invoice = frappe.get_doc(doctype, name)
        invoice.check_permission("read")
        for item in invoice.items:
            if not is_goods(item.item_code):
                continue
            row = {
                "item_code": item.item_code,
                "description": item.item_name or item.item_code,
                "hs_code": item.get("custom_hs_code")
                or frappe.get_cached_value("Item", item.item_code, "custom_hs_code"),
                "qty": abs(flt(item.qty)),
                "uom": item.uom,
                "value": abs(flt(item.base_net_amount)),
            }
            if direction == IMPORT:
                row.update(is_fixed_asset=cint(item.is_fixed_asset), sales_tax_rate=STANDARD_RATE)
            rows.append(row)
    return rows


@frappe.whitelist()
def make_goods_declaration(source_name: str, target_doc: str | None = None):
    """Draft of the declaration for a Purchase Invoice from abroad."""
    return _make_declaration(IMPORT, source_name)


@frappe.whitelist()
def make_export_declaration(source_name: str, target_doc: str | None = None):
    """Draft of the declaration for a Sales Invoice to a customer abroad."""
    return _make_declaration(EXPORT, source_name)


def _make_declaration(direction, name):
    frappe.has_permission(DECLARATION, "create", throw=True)
    doctype = INVOICE_TYPES[direction]
    invoice = frappe.get_doc(doctype, name)
    invoice.check_permission("read")
    if existing := get_declarations_of(doctype, [name], include_drafts=True).get(name):
        # Goods can come in several shipments, each with a declaration of its own.
        links = ", ".join(get_link_to_form(DECLARATION, other) for other in existing)
        frappe.msgprint(
            _("There is a Goods Declaration for this invoice already: {0}").format(links), alert=True
        )
    doc = frappe.new_doc(DECLARATION)
    doc.update({"direction": direction, "company": invoice.company})
    doc.append("invoices", {"invoice_type": doctype, "invoice": name})
    for row in get_goods(direction, [name]):
        doc.append("items", row)
    return doc


# ============================================================
# BOOKING IT
# ============================================================


def set_accounts(doc):
    """Those of the last declaration, or for the first one the accounts that this app creates."""
    if doc.direction != IMPORT or all(doc.get(field) for field in (*ACCOUNTS, "paid_from")):
        return
    last = frappe.get_all(
        DECLARATION,
        filters={"company": doc.company, "direction": IMPORT, "name": ["!=", cstr(doc.name)]},
        fields=["paid_from", *ACCOUNTS],
        order_by="creation desc",
        limit=1,
    )
    for fieldname, key in ACCOUNTS.items():
        if not doc.get(fieldname):
            doc.set(fieldname, (last and last[0][fieldname]) or get_or_create_account(doc.company, key))
    doc.paid_from = (
        doc.paid_from
        or (last and last[0].paid_from)
        or frappe.get_cached_value("Company", doc.company, "default_bank_account")
    )


def get_journal_entry(name, docstatus=("<", 2)):
    return frappe.db.get_value("Journal Entry", {"cheque_no": name, "docstatus": docstatus})


def _get_declaration(name):
    doc = frappe.get_doc(DECLARATION, name)
    doc.check_permission("read")
    if doc.docstatus != 1 or doc.direction != IMPORT:
        frappe.throw(_("Submit the declaration of an import first."))
    return doc


@frappe.whitelist()
def make_journal_entry(source_name: str, target_doc: str | None = None):
    """Draft for what was paid at the customs."""
    doc = _get_declaration(source_name)
    frappe.has_permission("Journal Entry", "create", throw=True)
    if existing := get_journal_entry(doc.name):
        frappe.throw(
            _("The declaration is booked already: {0}").format(get_link_to_form("Journal Entry", existing))
        )
    entry = frappe.new_doc("Journal Entry")
    entry.update(
        {
            "company": doc.company,
            "posting_date": doc.posting_date,
            # Shows which declaration it is about. The return finds the entry by it.
            "cheque_no": doc.name,
            "cheque_date": doc.cash_date or doc.gd_date,
            "user_remark": _("Paid at the customs, Goods Declaration {0}").format(doc.gd_no),
        }
    )
    for account, amount in (
        (doc.sales_tax_account, doc.total_sales_tax),
        (doc.additional_sales_tax_account, doc.total_additional_sales_tax),
        (doc.income_tax_account, doc.total_income_tax),
        (doc.duty_account, flt(doc.total_duties) + flt(doc.total_fed) + flt(doc.other_charges)),
        (doc.paid_from, -flt(doc.total_paid)),
    ):
        if amount := flt(amount, 2):
            entry.append(
                "accounts",
                {
                    "account": account,
                    "debit_in_account_currency": max(amount, 0),
                    "credit_in_account_currency": max(-amount, 0),
                },
            )
    if not entry.accounts:
        frappe.throw(_("There is nothing to book."))
    return entry


# ============================================================
# WHAT THE GOODS HAVE COST
# ============================================================


def get_receipts(doc):
    """[(doctype, name)] of what has brought the goods of these invoices into stock."""
    invoices = [row.invoice for row in doc.invoices]
    if not invoices:
        return []
    updates_stock = frappe.get_all(
        "Purchase Invoice",
        filters={"name": ["in", invoices], "update_stock": 1, "docstatus": 1},
        pluck="name",
    )
    others = [name for name in invoices if name not in updates_stock]
    receipts = set()
    if others:
        # Whichever of the two was made first.
        receipts.update(
            frappe.get_all(
                "Purchase Invoice Item",
                filters={"parent": ["in", others], "purchase_receipt": ["is", "set"]},
                pluck="purchase_receipt",
            )
        )
        receipts.update(
            frappe.get_all(
                "Purchase Receipt Item", filters={"purchase_invoice": ["in", others]}, pluck="parent"
            )
        )
        receipts = frappe.get_all(
            "Purchase Receipt",
            filters={"name": ["in", list(receipts)], "docstatus": 1, "is_return": 0},
            order_by="name",
            pluck="name",
        )
    return [
        *(("Purchase Invoice", name) for name in sorted(updates_stock)),
        *(("Purchase Receipt", name) for name in receipts),
    ]


@frappe.whitelist()
def make_landed_cost_voucher(source_name: str, target_doc: str | None = None):
    """Draft that adds the duties to the value of the goods: to each item its own, if the declaration
    says which item is which."""
    doc = _get_declaration(source_name)
    frappe.has_permission("Landed Cost Voucher", "create", throw=True)
    receipts = get_receipts(doc)
    if not receipts:
        frappe.throw(
            _(
                "Enter the invoices of the supplier on the declaration first, and bring the goods into stock: "
                "with a Purchase Receipt, or with Update Stock on the invoice."
            )
        )
    duties = defaultdict(float)
    for row in doc.items:
        duties[row.item_code] += flt(row.customs_duties) + flt(row.fed)
    total = flt(sum(duties.values()) + flt(doc.other_charges), 2)
    if not total:
        frappe.throw(_("There are no duties to add to the value of the goods."))

    voucher = frappe.new_doc("Landed Cost Voucher")
    voucher.company = doc.company
    for doctype, name in receipts:
        values = frappe.db.get_value(
            doctype, name, ["supplier", "posting_date", "base_grand_total as grand_total"], as_dict=True
        )
        voucher.append(
            "purchase_receipts", {"receipt_document_type": doctype, "receipt_document": name, **values}
        )
    voucher.get_items_from_purchase_receipts()
    voucher.append(
        "taxes",
        {
            "expense_account": doc.duty_account,
            "description": _("Customs duties, Goods Declaration {0}").format(doc.gd_no),
            "amount": total,
            "base_amount": total,
            "exchange_rate": 1,
        },
    )
    voucher.total_taxes_and_charges = total
    _distribute(voucher, duties, total)
    return voucher


def _distribute(voucher, duties, total):
    amounts = defaultdict(float)
    for item in voucher.get("items"):
        amounts[item.item_code] += flt(item.amount)
    if not all(amounts.get(item_code) for item_code, duty in duties.items() if duty):
        # The declaration calls the goods something else, or not everything has arrived.
        voucher.distribute_charges_based_on = "Amount"
        return
    voucher.distribute_charges_based_on = "Distribute Manually"
    # What belongs to no item, such as fees, goes by value.
    others, value = flt(total - sum(duties.values()), 2), sum(amounts.values())
    left = total
    for item in voucher.get("items"):
        share = flt(item.amount) / amounts[item.item_code] if amounts[item.item_code] else 0
        charge = duties[item.item_code] * share + (others * flt(item.amount) / value if value else 0)
        item.applicable_charges = flt(charge, 2)
        left -= item.applicable_charges
    if voucher.get("items"):
        last = max(voucher.get("items"), key=lambda item: flt(item.applicable_charges))
        last.applicable_charges = flt(last.applicable_charges + left, 2)
