"""The two annexes of the sales tax return about stock, as SRO 55(I)/2025 has them:

- H1: goods bought and sold. Commercial importers, distributors and wholesalers have to fill it in
- J: goods produced and sold. Manufacturers have to fill it in, both rule 14(1) of the Sales Tax Rules

FBR calculates the closing balance from the other columns. That only works out if all of them have the
same kind of value, so it is what the goods have cost, as in the stock ledger.
"""

from collections import defaultdict

import frappe
from frappe import _
from frappe.query_builder.functions import Sum
from frappe.utils import cint, create_batch, flt

from fbr_e_invoicing.api.build_fbr_payload import format_rate, get_scenario_id
from fbr_e_invoicing.api.fbr_annex import MONEY, NUMBER, TEXT, get_line
from fbr_e_invoicing.api.fbr_customs import STANDARD_RATE, get_abroad
from fbr_e_invoicing.api.fbr_purchase import BATCH_SIZE
from fbr_e_invoicing.api.fbr_reference import map_uom
from fbr_e_invoicing.api.fbr_tax import SALES_TAX, classify_output_tax, get_template_rates

ANNEX_H1, ANNEX_J = "Annex-H1", "Annex-J"
# FBR's own words, which are not translated: (name of the column, type)
COLUMNS = {
    ANNEX_H1: (
        ("Sr. No", TEXT),
        ("HS Code", TEXT),
        ("Unit of Measure", TEXT),
        ("Sales Tax Rate", TEXT),
        ("Opening Balance: Value of Goods", MONEY),
        ("Opening Balance: Quantity of Goods", NUMBER),
        ("Goods Purchased/Imported: Value of Goods", MONEY),
        ("Goods Purchased/Imported: Quantity of Goods", NUMBER),
        ("Domestic Taxable Supplies: Value of Goods", MONEY),
        ("Domestic Taxable Supplies: Quantity of Goods", NUMBER),
        ("Exempt goods: Value of Goods", MONEY),
        ("Exempt goods: Quantity of Goods", NUMBER),
        ("Domestic Zero-Rated supplies/Exports: Value of Goods", MONEY),
        ("Domestic Zero-Rated supplies/Exports: Quantity of Goods", NUMBER),
        ("Closing Balance: Value of Goods", MONEY),
        ("Closing Balance: Quantity of Goods", NUMBER),
    ),
    ANNEX_J: (
        ("Sr. No", TEXT),
        ("HS Code", TEXT),
        ("Description", TEXT),
        ("UoM", TEXT),
        ("Quantity in Opening Stock", NUMBER),
        ("Value of opening Stock", MONEY),
        ("Quantity Produced During the Month", NUMBER),
        ("Value of Quantity Produced during the Month", MONEY),
        ("Quantity Supplied Locally", NUMBER),
        ("Value of Supplies (Local)", MONEY),
        ("Quantity Exported", NUMBER),
        ("Value of Supplies (Export)", MONEY),
        ("Quantity of Closing Stock", NUMBER),
        ("Value of Closing Stock", MONEY),
    ),
}

# What can happen to goods in a month
OPENING, PURCHASED, PRODUCED, OTHER = "Opening", "Purchased", "Produced", "Other"
SUPPLIES = TAXABLE, EXEMPT, ZERO_RATED, EXPORTED = "Taxable", "Exempt", "Zero-Rated", "Exported"

DELIVERIES = ("Delivery Note", "Sales Invoice")
RECEIPTS = ("Purchase Receipt", "Purchase Invoice")
STOCK_ENTRY = "Stock Entry"
# Goods that somebody else makes from the material of the Company
MADE_BY_OTHERS = "Subcontracting Receipt"
# What decides about the movements of a document
DOCUMENT_FIELDS = {
    **dict.fromkeys(
        DELIVERIES,
        (
            "company",
            "currency",
            "shipping_address_name",
            "customer_address",
            "is_internal_customer as is_internal",
            "represents_company",
        ),
    ),
    **dict.fromkeys(RECEIPTS, ("company", "is_internal_supplier as is_internal", "represents_company")),
    STOCK_ENTRY: ("purpose",),
    MADE_BY_OTHERS: ("is_return",),
}
# Section 2(16) of the Sales Tax Act: packing and repacking make goods as well.
PRODUCTION = ("Manufacture", "Repack")
UNDONE_PRODUCTION = "Disassemble"
KINDS_OF_SCENARIOS = {"SN006": EXEMPT, "SN007": ZERO_RATED}


# ============================================================
# THE ANNEXES
# ============================================================


def get_annex_h1(company, from_date, to_date):
    """One line for each HS Code, unit and rate."""
    produced = _get_produced_items(company)
    stock = _get_stock(company, from_date, to_date)
    items = _get_items([item_code for item_code in stock if item_code not in produced])
    groups = defaultdict(_make_balance)
    for item_code, item in items.items():
        key = item.custom_hs_code or "", map_uom(item.stock_uom), _get_rate(item)
        for kind, amounts in stock[item_code].items():
            _add(groups[key][kind], amounts)
    lines = []
    for key in sorted(groups):
        balance = groups[key]
        columns = (
            balance[OPENING],
            balance[PURCHASED],
            _negate(balance[TAXABLE]),
            _negate(balance[EXEMPT]),
            _negate(balance[ZERO_RATED], balance[EXPORTED]),
            _get_closing(balance, PURCHASED),
        )
        # This annex has the value first.
        amounts = [amount for quantity, value in columns for amount in (value, quantity)]
        values = [str(len(lines) + 1), *key, *amounts]
        lines.append(_make_line(ANNEX_H1, company, values, balance[OTHER]))
    return lines


def get_annex_j(company, from_date, to_date):
    """One line for each item that the Company makes."""
    produced = _get_produced_items(company)
    stock = _get_stock(company, from_date, to_date)
    items = _get_items([item_code for item_code in stock if item_code in produced])
    lines = []
    for item in sorted(items.values(), key=lambda item: (item.custom_hs_code or "", item.name)):
        balance = stock[item.name]
        columns = (
            balance[OPENING],
            balance[PRODUCED],
            _negate(balance[TAXABLE], balance[EXEMPT], balance[ZERO_RATED]),
            _negate(balance[EXPORTED]),
            _get_closing(balance, PRODUCED),
        )
        details = [str(len(lines) + 1), item.custom_hs_code, item.item_name, map_uom(item.stock_uom)]
        values = [*details, *(amount for amounts in columns for amount in amounts)]
        lines.append(_make_line(ANNEX_J, company, values, _sum(balance[OTHER], balance[PURCHASED])))
    return lines


def get_other_columns():
    """What FBR does not ask for. If they have something in them, the closing balance of the annex is not
    the one of the stock ledger."""
    return ((_("Other Stock Movements: Quantity"), NUMBER), (_("Other Stock Movements: Value"), MONEY))


def _make_line(annex, company, values, others):
    names = (*COLUMNS[annex], *get_other_columns())
    line = {}
    for (name, fieldtype), value in zip(names, (*values, *others), strict=True):
        # Adding zero turns -0.0 into 0.0.
        line[name] = value if fieldtype == TEXT else flt(value, 2 if fieldtype == MONEY else 4) + 0.0
    return get_line(names, company, line)


def _make_balance():
    """{kind: [quantity, value]}"""
    return defaultdict(lambda: [0.0, 0.0])


def _add(total, amounts):
    for index, amount in enumerate(amounts):
        total[index] += flt(amount)


def _sum(*parts):
    return [sum(amounts) for amounts in zip(*parts, strict=True)]


def _negate(*parts):
    """The stock ledger has what goes out below zero."""
    return [-amount for amount in _sum(*parts)]


def _get_closing(balance, kind_of_receipt):
    return _sum(*(balance[kind] for kind in (OPENING, kind_of_receipt, *SUPPLIES)))


# ============================================================
# THE STOCK LEDGER
# ============================================================


def _get_stock(company, from_date, to_date):
    """{item: {kind: [quantity, value]}}"""
    ledger = frappe.qb.DocType("Stock Ledger Entry")
    query = (
        frappe.qb.from_(ledger)
        .select(ledger.item_code, Sum(ledger.actual_qty), Sum(ledger.stock_value_difference))
        .where((ledger.company == company) & (ledger.is_cancelled == 0))
        .groupby(ledger.item_code)
    )
    stock = defaultdict(_make_balance)
    for item_code, *amounts in query.where(ledger.posting_date < from_date).run():
        _add(stock[item_code][OPENING], amounts)

    movements = (
        query.select(ledger.voucher_type, ledger.voucher_no)
        .where(ledger.posting_date[from_date:to_date])
        .groupby(ledger.voucher_type, ledger.voucher_no)
    ).run()
    documents = _get_documents(movements)
    for item_code, quantity, value, *document in movements:
        kind = _get_kind(item_code, quantity, document[0], documents.get(tuple(document)))
        _add(stock[item_code][kind], (quantity, value))
    # Items that are neither there nor were would only be lines of zeros.
    return {
        item_code: balance
        for item_code, balance in stock.items()
        if any(abs(amount) >= 0.0001 for amounts in balance.values() for amount in amounts)
    }


def _get_documents(movements):
    """{(doctype, name): document}, with `is_abroad` for deliveries"""
    names = defaultdict(set)
    for *_amounts, doctype, name in movements:
        names[doctype].add(name)
    documents = {}
    for doctype, fields in DOCUMENT_FIELDS.items():
        for batch in create_batch(sorted(names[doctype]), BATCH_SIZE):
            rows = frappe.get_all(doctype, filters={"name": ["in", batch]}, fields=["name", *fields])
            abroad = get_abroad(doctype, rows) if doctype in DELIVERIES else ()
            for row in rows:
                documents[doctype, row.name] = frappe._dict(row, is_abroad=row.name in abroad)
    return documents


def _get_kind(item_code, quantity, doctype, document):
    if not document or (cint(document.is_internal) and document.represents_company == document.company):
        # Goods that stay within the Company are not supplied to anybody.
        return OTHER
    if doctype in DELIVERIES:
        return EXPORTED if document.is_abroad else _get_kind_of_sale(_get_sale_type(item_code))
    if doctype in RECEIPTS:
        return PURCHASED
    # What is made comes in, and what is used up goes out. If it is undone, it is the other way round.
    is_undone = cint(document.is_return) or document.purpose == UNDONE_PRODUCTION
    is_production = is_undone or doctype == MADE_BY_OTHERS or document.purpose in PRODUCTION
    return PRODUCED if is_production and (flt(quantity) > 0) != bool(is_undone) else OTHER


def _get_produced_items(company):
    """The items that the Company has ever made, or that somebody has made for it."""
    return {
        *_get_items_of(STOCK_ENTRY, "Stock Entry Detail", company),
        *_get_items_of(MADE_BY_OTHERS, "Subcontracting Receipt Item", company),
    }


def _get_items_of(doctype, child_doctype, company):
    document, row = frappe.qb.DocType(doctype), frappe.qb.DocType(child_doctype)
    query = (
        frappe.qb.from_(row)
        .join(document)
        .on(document.name == row.parent)
        .select(row.item_code)
        .distinct()
        .where((document.company == company) & (document.docstatus == 1))
    )
    if doctype == STOCK_ENTRY:
        query = query.where(document.purpose.isin(PRODUCTION) & (row.is_finished_item == 1))
    return [item_code for (item_code,) in query.run()]


# ============================================================
# THE ITEMS
# ============================================================


def _get_items(names):
    items = {}
    for batch in create_batch(sorted(names), BATCH_SIZE):
        for row in frappe.get_all(
            "Item",
            filters={"name": ["in", batch]},
            fields=[
                "name",
                "item_name",
                "stock_uom",
                "custom_hs_code",
                "custom_sale_type",
                "custom_fbr_rate",
            ],
        ):
            items[row.name] = frappe._dict(row, templates=[])
        for row in frappe.get_all(
            "Item Tax",
            filters={"parenttype": "Item", "parent": ["in", batch]},
            fields=["parent", "item_tax_template"],
            order_by="parent asc, idx asc",
        ):
            items[row.parent].templates.append(row.item_tax_template)
    return items


def _get_sale_type(item_code):
    return frappe.get_cached_value("Item", item_code, "custom_sale_type")


def _get_kind_of_sale(sale_type):
    return KINDS_OF_SCENARIOS.get(get_scenario_id(sale_type), TAXABLE)


def _get_rate(item):
    """The rate at which it is usually sold, as FBR writes it."""
    kind = _get_kind_of_sale(item.custom_sale_type)
    if kind == EXEMPT:
        return "Exempt"
    if item.custom_fbr_rate:
        return item.custom_fbr_rate
    if kind == ZERO_RATED:
        return format_rate(0)
    for template in item.templates:
        if rate := get_template_rates(template, classify_output_tax)[SALES_TAX]:
            return format_rate(rate)
    return format_rate(STANDARD_RATE)
