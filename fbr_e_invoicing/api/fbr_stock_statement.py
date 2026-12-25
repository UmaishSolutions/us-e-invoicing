"""The FBR Stock Statement: what a Company has bought in a month, how much of it was used, and for what.

Two annexes of the sales tax return come from it:

- F: the value, the sales tax and the value addition tax that are carried forward, SRO 757(I)/2016. Row 27
  of the return is its last line
- H: the same for each item, with what it was used for, SRO 918(I)/2019. FBR pays a refund by it

What is left of an item is what is in stock at the end of the month, and the rest was used. What for follows
from the sales of the month: those of the item itself, or those of the goods that were made of it.
"""

from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import (
    add_days,
    add_months,
    cint,
    create_batch,
    cstr,
    flt,
    formatdate,
    get_last_day,
    getdate,
    now_datetime,
)

from fbr_e_invoicing.api.build_fbr_payload import format_rate, get_scenario_id
from fbr_e_invoicing.api.fbr_annex import MONEY, NUMBER, TEXT, get_line
from fbr_e_invoicing.api.fbr_claims import (
    get_import_lines,
    get_purchase_lines,
    split_declared,
    sum_up,
    write_down,
)
from fbr_e_invoicing.api.fbr_customs import DECLARATION, DECLARED_ITEM, IMPORT
from fbr_e_invoicing.api.fbr_deadlines import SALES_TAX_RETURN, get_period
from fbr_e_invoicing.api.fbr_monthly import get_previous, get_statement, is_next_month
from fbr_e_invoicing.api.fbr_more_annexes import put_below
from fbr_e_invoicing.api.fbr_purchase import BATCH_SIZE, get_purchases
from fbr_e_invoicing.api.fbr_reference import map_uom
from fbr_e_invoicing.api.fbr_stock_annexes import (
    EXEMPT,
    EXPORTED,
    OPENING,
    PRODUCTION,
    PURCHASED,
    SUPPLIES,
    TAXABLE,
    ZERO_RATED,
    get_kind_of_sale,
    get_produced_items,
    get_stock,
)
from fbr_e_invoicing.api.fbr_withheld_sales_tax import LAST_CHAPTER_OF_GOODS
from fbr_e_invoicing.fbr_e_invoicing.report.fbr_input_tax_report.fbr_input_tax_report import (
    claims_service_tax,
)
from fbr_e_invoicing.fbr_e_invoicing.report.fbr_sales_tax_report.fbr_sales_tax_report import (
    SERVICES,
    get_data,
)

STATEMENT, STATEMENT_ITEM = "FBR Stock Statement", "FBR Stock Statement Item"
ANNEX_F, ANNEX_H = "Annex-F", "Annex-H"
DOMESTIC, IMPORTED = "Domestic", "Imported"

# The fields of a row are called `opening_qty`, `taxable_value` and so on: a stage and one of these. `vat`
# is the value addition tax on imports, as FBR abbreviates it.
MEASURES = QTY, VALUE, TAX, VAT = "qty", "value", "tax", "vat"
AMOUNTS = (VALUE, TAX, VAT)
USES = {TAXABLE: "taxable", EXEMPT: "exempt", ZERO_RATED: "zero_rated"}
STAGES = ("opening", "received", *USES.values(), "closing")
ALL_TAXABLE = {TAXABLE: 1.0, EXEMPT: 0.0, ZERO_RATED: 0.0}
# A service has the quantity 1, however much tax is on it.
QTY_PRECISION = 6
# Of the first statement: how long ago what is still in stock can have been bought.
MONTHS_BACK = 12
# FBR takes a claim for this long after the return was due, note to Annex-H.
REFUND_DAYS = 120
MAX_NAMED = 8

# FBR's own words, which are not translated: (name of the column, type)
MOVEMENTS = (
    "Opening Balance",
    "Purchased/Imported during the month",
    "Consumed/Sold during the month (Domestic Taxable Supplies)",
    "Consumed/Sold (Exempt Supplies)",
    "Consumed/Exported (Zero rated/Exports)",
    "Closing Balance",
)
COLUMNS = {
    ANNEX_F: (
        ("Sr.", TEXT),
        ("Description", TEXT),
        ("Domestic Purchases", MONEY),
        ("Imports", MONEY),
        ("Total", MONEY),
    ),
    ANNEX_H: (
        ("Sr.", TEXT),
        ("HS Code", TEXT),
        ("Item Description", TEXT),
        ("Unit of Measure", TEXT),
        ("Item Type", TEXT),
        *put_below("Value of Input Goods", [(name, MONEY) for name in MOVEMENTS]),
        *put_below("Quantity of Goods", [(name, NUMBER) for name in MOVEMENTS]),
        *put_below("Input Tax Involved", [(name, MONEY) for name in MOVEMENTS]),
    ),
}
CARRIED_FORWARD = {VALUE: "Value", TAX: "Sales Tax Excluding VAT", VAT: "Value Addition Tax"}
LINES_OF_F = (
    ("a", "Opening Balance", ("opening",)),
    ("b", "Purchased/Imported during the Period", ("received",)),
    ("c", "Consumed/Sold during the Period", tuple(USES.values())),
    ("d", "Closing Balance", ("closing",)),
)

# The types of Annex-H, in its order
ITEM_TYPES = (
    "Direct raw material",
    "Indirect raw material (accessories)",
    "Dyes and Chemicals",
    "Packing material",
    "Processing charges",
    "Utilities (electricity, gas)",
    "Alternate energy (furnace oil, diesel, coal etc.)",
    "Spare parts",
    "Oil and lubricants",
    "Machinery",
    "Other fixed assets",
    "Services",
    "Same-state goods",
    "Others",
)
RAW_MATERIAL, _ACCESSORIES, CHEMICALS, PACKING, PROCESSING, UTILITIES, ENERGY = ITEM_TYPES[:7]
_SPARE_PARTS, LUBRICANTS, MACHINERY, FIXED_ASSETS, SERVICE, SAME_STATE, OTHERS = ITEM_TYPES[7:]
# What the beginning of an HS Code tells about it. The longest one counts.
TYPES_OF_CODES = {
    "2710195": LUBRICANTS,
    "271121": UTILITIES,
    "2716": UTILITIES,
    "3403": LUBRICANTS,
    **dict.fromkeys(("2701", "2702", "2703", "2704", "2710"), ENERGY),
    **dict.fromkeys(("3923", "4415", "4819", "6305", "7010"), PACKING),
    **dict.fromkeys(("28", "29", "32", "38"), CHEMICALS),
}
MACHINES = (84, 85)
PROCESSING_SCENARIO = "SN016"


# ============================================================
# ONE ROW
# ============================================================


def calculate_row(row):
    """What was used and what is left, at the average value and tax of all there was."""
    there = {measure: _get_all(row, measure) for measure in MEASURES}
    left = {QTY: flt(there[QTY], QTY_PRECISION), **{measure: flt(there[measure], 2) for measure in AMOUNTS}}
    for use in USES.values():
        used = _get(row, use, QTY)
        # Without a quantity there is nothing that could be left.
        share = used / there[QTY] if flt(there[QTY], QTY_PRECISION) else float(use == USES[TAXABLE])
        left[QTY] = flt(left[QTY] - used, QTY_PRECISION)
        for measure in AMOUNTS:
            amount = flt(there[measure] * share, 2)
            row.set(f"{use}_{measure}", amount)
            left[measure] = flt(left[measure] - amount, 2)
    if not left[QTY]:
        # A paisa from rounding has no goods that it could belong to.
        most = max(USES.values(), key=lambda use: abs(_get(row, use, QTY)))
        for measure in AMOUNTS:
            row.set(f"{most}_{measure}", flt(_get(row, most, measure) + left[measure], 2))
            left[measure] = 0.0
    for measure, amount in left.items():
        row.set(f"closing_{measure}", amount)


def _get(row, stage, measure):
    return flt(row.get(f"{stage}_{measure}"))


def _get_all(row, measure):
    """What was there at the start of the month, and what came in"""
    return _get(row, "opening", measure) + _get(row, "received", measure)


def get_totals(doc):
    """The input tax of all rows, with the value addition tax in it: {field of the statement: amount}"""

    def add_up(stage, *measures):
        return flt(sum(_get(row, stage, measure) for row in doc.items for measure in measures), 2)

    return {
        "opening_tax": add_up("opening", TAX, VAT),
        "received_tax": add_up("received", TAX, VAT),
        **{f"tax_on_{use}": add_up(use, TAX, VAT) for use in USES.values()},
        "closing_tax": add_up("closing", TAX, VAT),
        "closing_vat": add_up("closing", VAT),
    }


# ============================================================
# FROM THE BOOKS
# ============================================================


def fill(doc):
    """Rows for all that was there or came in, and what to look at. People can change them afterwards:
    saving only calculates again what was used and what is left."""
    period = doc.company, doc.from_date, doc.to_date
    stock, produced = get_stock(*period), get_produced_items(doc.company)
    claims = claims_service_tax(doc.company, doc.to_date)
    rows, notes = {}, doc.get_open_notes()
    previous = get_previous(STATEMENT, doc.company, doc.from_date)
    if previous:
        _carry_forward(previous, rows)
        if not is_next_month(previous, doc.from_date):
            notes.append(
                _(
                    "The last FBR Stock Statement is that of {0}. What was bought and used in between is missing."
                ).format(formatdate(previous.to_date, "MMMM yyyy"))
            )
    else:
        _estimate_opening(doc, claims, stock, produced, rows)
        notes.append(
            _(
                "This is the first FBR Stock Statement. The opening balance is an estimate: what was in stock, "
                "at the value and tax of the last purchases. Compare it with the last Annex-F or H at FBR."
            )
        )
    _add_lines(_get_lines(*period, claims), "received", rows)
    # What came and went back in the same month is no row.
    rows = {key: row for key, row in rows.items() if _has_amounts(row)}

    items = _get_items({item_code for item_code, _origin in rows})
    uses = _get_uses(*period)
    sales = get_data(
        frappe._dict(company=doc.company, from_date=doc.from_date, to_date=doc.to_date),
        ignore_permissions=True,
    )
    early = _use(rows, items, stock, _Shares(stock, uses, get_shares_of_supplies(sales)))
    if early:
        notes.append(
            _(
                "More of these counts as used than the stock ledger has issued: {0}. That is right if the goods "
                "came before their invoice. If they are still on the way, lower what was used."
            ).format(name_some(early))
        )
    if nameless := sorted(
        {
            cstr(row.description)
            for (_name, origin), row in rows.items()
            if origin == IMPORTED and not row.item_code
        }
    ):
        notes.append(
            _(
                "The Goods Declaration does not say which Item these are, so they count as used: {0}. Lower "
                "what was used if some of it is left."
            ).format(name_some(nameless))
        )
    materials = _get_materials(items) | set(uses)
    for (item_code, _origin), row in rows.items():
        item, balance = items.get(item_code) or frappe._dict(), stock.get(item_code) or {}
        is_sold = any(balance[kind][0] < 0 for kind in SUPPLIES if kind in balance)
        row.item_type = row.item_type or guess_item_type(row, item, item_code in materials, is_sold)
    order = {name: number for number, name in enumerate(ITEM_TYPES)}
    doc.set("items", [])
    for row in sorted(rows.values(), key=lambda row: (order[row.item_type], cstr(row.description))):
        doc.append("items", row)
    doc.to_check = "\n".join(notes)
    doc.filled_on, doc.fingerprint = now_datetime(), get_fingerprint(doc)


def _has_amounts(row):
    return any(
        flt(_get(row, stage, measure), QTY_PRECISION)
        for stage in ("opening", "received")
        for measure in MEASURES
    )


def get_fingerprint(doc):
    """Changes with the purchases and imports of the month, and with the statement before."""
    period = doc.company, doc.from_date, doc.to_date
    previous = get_previous(STATEMENT, doc.company, doc.from_date, "closing_tax", "closing_vat")
    return write_down(
        [
            *sum_up("Purchase Invoice", *period, "base_net_total", "base_total_taxes_and_charges"),
            *sum_up(DECLARATION, *period, "total_paid", direction=IMPORT),
            *([previous.closing_tax, previous.closing_vat] if previous else []),
        ]
    )


def name_some(names):
    text = ", ".join(names[:MAX_NAMED])
    return _("{0} and {1} more").format(text, len(names) - MAX_NAMED) if len(names) > MAX_NAMED else text


def _get_lines(company, from_date, to_date, claims):
    """All that rows 1 to 4 of the return are made of."""
    purchases = get_purchases(company, from_date, to_date, ignore_permissions=True)
    lines = get_purchase_lines(split_declared(purchases)[0], claims)
    return [*(line for line in lines if line.row), *get_import_lines(company, from_date, to_date)]


def _add_lines(lines, stage, rows):
    """`rows`: {(item or description, origin): row}"""
    items = _get_items({line.item_code for line in lines})
    for line in lines:
        item = items.get(line.item_code) or frappe._dict()
        key = line.item_code or line.description, IMPORTED if line.is_imported else DOMESTIC
        row = rows.get(key)
        if not row:
            row = rows[key] = frappe._dict(
                item_code=line.item_code,
                description=item.item_name or line.description,
                hs_code=item.custom_hs_code or line.hs_code,
                uom=item.stock_uom or line.uom,
                origin=key[1],
                is_fixed_asset=line.is_fixed_asset,
            )
        row.sales_tax_rate = line.rate or flt(row.sales_tax_rate)
        for measure, amount in (
            (QTY, line.qty * (line.conversion_factor or _get_conversion_factor(line, item))),
            (VALUE, line.value),
            (TAX, line.tax),
            (VAT, line.value_addition_tax),
        ):
            row[f"{stage}_{measure}"] = _get(row, stage, measure) + amount


def _get_conversion_factor(line, item):
    """The customs may count the goods in another unit than the stock ledger."""
    if not (line.uom and item.stock_uom) or line.uom == item.stock_uom:
        return 1.0
    from erpnext.stock.get_item_details import get_conversion_factor

    return flt(get_conversion_factor(item.name, line.uom).get("conversion_factor")) or 1.0


def _get_items(names):
    items = {}
    for batch in create_batch(sorted(name for name in names if name), BATCH_SIZE):
        for row in frappe.get_all(
            "Item",
            filters={"name": ["in", batch]},
            fields=[
                "name",
                "item_name",
                "stock_uom",
                "is_stock_item",
                "is_fixed_asset",
                "custom_hs_code",
                "custom_sale_type",
            ],
        ):
            items[row.name] = row
    return items


# ============================================================
# WHAT WAS THERE AT THE START
# ============================================================


DETAILS = ("item_code", "description", "hs_code", "uom", "origin", "item_type", "sales_tax_rate")


def _carry_forward(previous, rows):
    """What was left at the end of the statement before"""
    for row in frappe.get_all(
        STATEMENT_ITEM,
        filters={"parenttype": STATEMENT, "parent": previous.name},
        fields=[*DETAILS, *(f"closing_{measure}" for measure in MEASURES)],
        order_by="idx asc",
    ):
        amounts = {f"opening_{measure}": flt(row.pop(f"closing_{measure}")) for measure in MEASURES}
        if any(amounts.values()):
            _add_opening(row, amounts, rows)


def _add_opening(row, amounts, rows):
    """An item can come from several months, and people can divide it among several rows."""
    empty = frappe._dict(row, **dict.fromkeys(amounts, 0.0))
    there = rows.setdefault((row.item_code or row.description, row.origin), empty)
    for fieldname, amount in amounts.items():
        there[fieldname] += amount


def _estimate_opening(doc, claims, stock, produced, rows):
    """Without a statement before: what was in stock then is what was bought last."""
    bought = _get_bought_items(
        doc.company, add_months(doc.from_date, -MONTHS_BACK), add_days(doc.from_date, -1)
    )
    missing = {
        item_code: balance[OPENING][0]
        for item_code, balance in stock.items()
        if item_code in bought and item_code not in produced and flt(balance[OPENING][0], QTY_PRECISION) > 0
    }
    for months in range(1, MONTHS_BACK + 1):
        if not missing:
            return
        start = add_months(doc.from_date, -months)
        lines = _get_lines(doc.company, start, get_last_day(start), claims)
        found = {}
        _add_lines([line for line in lines if line.item_code in missing], "opening", found)
        for (item_code, _origin), row in found.items():
            wanted = missing.get(item_code)
            if not wanted or row.opening_qty <= 0:
                continue
            share = min(wanted / row.opening_qty, 1)
            amounts = {f"opening_{measure}": _get(row, "opening", measure) * share for measure in MEASURES}
            _add_opening(row, amounts, rows)
            missing[item_code] = flt(wanted - amounts["opening_qty"], QTY_PRECISION)
            if missing[item_code] <= 0:
                del missing[item_code]


def _get_bought_items(company, from_date, to_date):
    """The items on the purchases and imports of a period"""
    found = set()
    for doctype, child_doctype in (
        ("Purchase Invoice", "Purchase Invoice Item"),
        (DECLARATION, DECLARED_ITEM),
    ):
        document, row = frappe.qb.DocType(doctype), frappe.qb.DocType(child_doctype)
        query = (
            frappe.qb.from_(row)
            .join(document)
            .on(document.name == row.parent)
            .select(row.item_code)
            .distinct()
            .where((document.company == company) & (document.docstatus == 1))
            .where(document.posting_date[from_date:to_date])
        )
        found.update(item_code for (item_code,) in query.run())
    return found


# ============================================================
# WHAT IT WAS USED FOR
# ============================================================


class _Shares:
    """How the use of an item is divided among the kinds of supplies."""

    def __init__(self, stock, uses, of_supplies):
        self.stock, self.uses, self.of_supplies, self.found = stock, uses, of_supplies, {}

    def get(self, item_code):
        """By what was sold of it in the month, and of the goods that were made of it. Where that says
        nothing, by the value of all supplies, rule 25 of the Sales Tax Rules."""
        if item_code in self.found:
            return self.found[item_code]
        # Goods that are repacked back and forth would never come to an end.
        self.found[item_code] = self.of_supplies
        weights = dict.fromkeys(USES, 0.0)
        balance = self.stock.get(item_code) or {}
        for kind in SUPPLIES:
            if kind in balance:
                weights[ZERO_RATED if kind == EXPORTED else kind] -= flt(balance[kind][0])
        weights = {kind: max(quantity, 0.0) for kind, quantity in weights.items()}
        for product, quantity in self.uses.get(item_code, {}).items():
            for kind, share in self.get(product).items():
                weights[kind] += quantity * share
        if total := sum(weights.values()):
            self.found[item_code] = {kind: weight / total for kind, weight in weights.items()}
        return self.found[item_code]


def get_shares_of_supplies(sales):
    """The same of all supplies by their value. `sales`: rows of the FBR Sales Tax Report"""
    values = dict.fromkeys(USES, 0.0)
    for row in sales:
        if row.sales_tax_on == SERVICES:
            # They are in the return of a province.
            continue
        is_export = row.abroad and not row.sales_tax
        values[ZERO_RATED if is_export else get_kind_of_sale(row.sale_type)] += row.value
    values = {kind: max(value, 0.0) for kind, value in values.items()}
    total = sum(values.values())
    return {kind: value / total for kind, value in values.items()} if total else ALL_TAXABLE


def _use(rows, items, stock, shares):
    """Fill in what was used. Returns the names of those of which the stock ledger has issued less."""
    parts, early = defaultdict(list), []
    for (item_code, _origin), row in rows.items():
        parts[item_code].append(row)
    for item_code, group in parts.items():
        is_stocked = item_code in items and cint(items[item_code].is_stock_item)
        balance = stock.get(item_code, {}) if is_stocked else {}
        for row in group:
            if not is_stocked and not flt(_get_all(row, QTY), QTY_PRECISION):
                # A service, or what only changes the value of one.
                row.received_qty = _get(row, "received", QTY) + 1
        there = [max(_get_all(row, QTY), 0.0) for row in group]
        total = sum(there)
        in_stock = sum(quantity for quantity, _value in balance.values())
        left = min(max(in_stock, 0.0), total)
        of_item = shares.get(item_code)
        for row, quantity in zip(group, there, strict=True):
            kept = left * quantity / total if total else 0.0
            used = flt(_get_all(row, QTY) - kept, QTY_PRECISION)
            for kind in (EXEMPT, ZERO_RATED):
                row[f"{USES[kind]}_qty"] = flt(used * of_item[kind], QTY_PRECISION)
            row.taxable_qty = flt(used - row.exempt_qty - row.zero_rated_qty, QTY_PRECISION)
        if is_stocked:
            issued = -sum(
                quantity for kind, (quantity, _value) in balance.items() if kind not in (OPENING, PURCHASED)
            )
            if flt(total - left - max(issued, 0.0), 3) > 0:
                early.append(group[0].description)
    return early


def _get_uses(company, from_date, to_date):
    """{material: {what was made of it: quantity of the material}}"""
    uses = defaultdict(lambda: defaultdict(float))

    def add(material, product, quantity):
        if material != product:
            uses[material][product] += flt(quantity)

    entry, detail = frappe.qb.DocType("Stock Entry"), frappe.qb.DocType("Stock Entry Detail")
    rows = (
        frappe.qb.from_(detail)
        .join(entry)
        .on(entry.name == detail.parent)
        .select(
            entry.name,
            entry.work_order,
            detail.item_code,
            detail.transfer_qty,
            detail.basic_amount,
            detail.is_finished_item,
            detail.s_warehouse,
        )
        .where((entry.company == company) & (entry.docstatus == 1))
        .where(entry.purpose.isin([*PRODUCTION, "Material Consumption for Manufacture"]))
        .where(entry.posting_date[from_date:to_date])
    ).run(as_dict=True)
    materials, products, orders = defaultdict(list), defaultdict(list), {}
    for row in rows:
        orders[row.name] = row.work_order
        if cint(row.is_finished_item):
            products[row.name].append(row)
        elif row.s_warehouse:
            materials[row.name].append(row)
    made = _get_products_of_orders({orders[name] for name in materials if name not in products})
    for name, group in materials.items():
        weights = {row.item_code: flt(row.basic_amount) or flt(row.transfer_qty) for row in products[name]}
        if not weights and orders[name] in made:
            weights = {made[orders[name]]: 1.0}
        total = sum(weights.values())
        for row in group if total else ():
            for product, weight in weights.items():
                add(row.item_code, product, flt(row.transfer_qty) * weight / total)

    receipt = frappe.qb.DocType("Subcontracting Receipt")
    supplied = frappe.qb.DocType("Subcontracting Receipt Supplied Item")
    for row in (
        frappe.qb.from_(supplied)
        .join(receipt)
        .on(receipt.name == supplied.parent)
        .select(supplied.rm_item_code, supplied.main_item_code, supplied.consumed_qty)
        .where((receipt.company == company) & (receipt.docstatus == 1) & (receipt.is_return == 0))
        .where(receipt.posting_date[from_date:to_date])
    ).run():
        add(*row)
    return uses


def _get_products_of_orders(names):
    names = sorted(name for name in names if name)
    return dict(
        frappe.get_all(
            "Work Order", filters={"name": ["in", names]}, fields=["name", "production_item"], as_list=True
        )
    )


# ============================================================
# THE TYPES OF ITEMS
# ============================================================


def _get_materials(names):
    """Those that a bill of materials needs"""
    return {
        item_code
        for batch in create_batch(list(names), BATCH_SIZE)
        for item_code in frappe.get_all(
            "BOM Item", filters={"item_code": ["in", batch], "docstatus": 1}, pluck="item_code"
        )
    }


def guess_item_type(row, item, is_material, is_sold):
    """The next statement takes over what people have chosen."""
    code = cstr(row.hs_code).replace(".", "")
    chapter = cint(code[:2])
    if cint(row.is_fixed_asset) or cint(item.is_fixed_asset):
        return MACHINERY if chapter in MACHINES else FIXED_ASSETS
    if get_scenario_id(item.custom_sale_type) == PROCESSING_SCENARIO:
        return PROCESSING
    if chapter > LAST_CHAPTER_OF_GOODS:
        return SERVICE
    if is_sold and not is_material:
        return SAME_STATE
    for beginning in sorted(TYPES_OF_CODES, key=len, reverse=True):
        if code.startswith(beginning):
            return TYPES_OF_CODES[beginning]
    if is_material:
        return RAW_MATERIAL
    if cint(item.is_stock_item):
        return SAME_STATE
    return OTHERS if chapter else SERVICE


# ============================================================
# FOR THE RETURN
# ============================================================


def add_to_return(doc, sales, bought, add, notes):
    """Rows 7 and 27 of an FBR Sales Tax Return. Returns the totals of the statement, if there is one.
    `sales` and `bought`: what the return is made of"""
    fields = [
        "name",
        "docstatus",
        "received_tax",
        "tax_on_taxable",
        "tax_on_exempt",
        "tax_on_zero_rated",
        "closing_vat",
    ]
    filters = {"company": doc.company, "from_date": doc.from_date, "docstatus": ["<", 2]}
    statement = frappe.db.get_value(STATEMENT, filters, fields, as_dict=True)
    if statement and statement.docstatus:
        add("7", 0, flt(statement.tax_on_exempt))
        add("27", 0, flt(statement.closing_vat))
        return statement
    if statement:
        notes.append(
            _("{0} is still a draft. Submit it, and this return takes rows {1} and {2} from it.").format(
                statement.name, 7, 27
            )
        )
    elif reasons := _get_reasons(doc, get_shares_of_supplies(sales)[EXEMPT], bought):
        notes.append(
            " ".join([*reasons, _("Create an FBR Stock Statement for this month: it works this out.")])
        )
    return None


def _get_reasons(doc, exempt, bought):
    """Why this month needs a statement. `exempt`: the share of the sales"""
    reasons = []
    if exempt > 0:
        reasons.append(
            _(
                "{0}% of the sales are exempt. Input tax that belongs to them cannot be claimed, rule 25 of "
                "the Sales Tax Rules."
            ).format(f"{100 * exempt:.1f}")
        )
    if value_addition_tax := sum(line.value_addition_tax for line in bought):
        reasons.append(
            _(
                "{0} of the input tax is value addition tax on imports, which FBR does not refund. What is left "
                "of it belongs in row {1}."
            ).format(doc.format_amount(value_addition_tax), 27)
        )
    if flt(doc.refund_claimed):
        due_date = get_period(SALES_TAX_RETURN, getdate(doc.to_date))[2]
        reasons.append(
            _("FBR pays no refund without Annex-H, and takes it until {0}.").format(
                formatdate(add_days(due_date, REFUND_DAYS))
            )
        )
    if not reasons and frappe.db.exists(
        STATEMENT, {"company": doc.company, "docstatus": 1, "from_date": ["<", doc.from_date]}
    ):
        reasons.append(_("The earlier months have an FBR Stock Statement, this one has none."))
    return reasons


def check_return(doc, statement, tax, carried, notes):
    """`tax`: {row: amount} of the whole return. `carried`: what row 27 would be with enough credit"""
    if carried > tax["27"]:
        notes.append(
            _(
                "{0} of value addition tax would be carried forward, but only {1} of credit is left. Row {2} "
                "cannot have more than that."
            ).format(doc.format_amount(carried), doc.format_amount(tax["27"]), 27)
        )
    if not statement:
        return
    # The tax that steel makers pay on their own generation of electricity is in row 1a, but on no purchase.
    claimed = tax["1"] + tax["1a"] - tax["23c"] + tax["3"] + tax["4"]
    if abs(claimed - flt(statement.received_tax)) >= 1:
        notes.append(
            _(
                "Rows 1 to 4 have {0} of input tax, but {1} has {2}. FBR compares the two: revise the "
                "statement, or your adjustments."
            ).format(doc.format_amount(claimed), statement.name, doc.format_amount(statement.received_tax))
        )
    # As FBR's system for refunds works it out: only what was used can be refunded.
    used = flt(statement.tax_on_zero_rated) + flt(statement.tax_on_taxable)
    limit = max(min(tax["28"], used - tax["17"]), 0)
    if flt(doc.refund_claimed) > flt(limit, 2):
        notes.append(
            _(
                "FBR will refund {0} at most: the input tax of what was used for exports and taxable supplies, "
                "less the output tax."
            ).format(doc.format_amount(limit))
        )


def get_amounts_of_return(company, from_date):
    """What the return takes from the statement of this month"""
    filters = {"company": company, "from_date": from_date, "docstatus": 1}
    return list(frappe.db.get_value(STATEMENT, filters, ["tax_on_exempt", "closing_vat"]) or [])


# ============================================================
# THE ANNEXES
# ============================================================


def get_annex_f(company, from_date, to_date):
    statement = get_statement(STATEMENT, company, to_date, docstatus=["<", 2])
    lines = []
    for number, (measure, heading) in enumerate(CARRIED_FORWARD.items(), 1) if statement else ():
        for letter, name, stages in LINES_OF_F:
            amounts = dict.fromkeys((DOMESTIC, IMPORTED), 0.0)
            for row in statement.items:
                amounts[row.origin] += sum(_get(row, stage, measure) for stage in stages)
            if measure == VAT:
                # It is only on imports.
                name = name.replace("Purchased/", "")
            values = {
                "Sr.": f"{number}{letter}",
                "Description": f"{heading}: {name}",
                "Domestic Purchases": None if measure == VAT else flt(amounts[DOMESTIC], 2),
                "Imports": flt(amounts[IMPORTED], 2),
                "Total": flt(sum(amounts.values()), 2),
            }
            lines.append(get_line(COLUMNS[ANNEX_F], company, values))
    return lines


def get_annex_h(company, from_date, to_date):
    """One line for each item, whether it was bought in Pakistan or imported."""
    statement = get_statement(STATEMENT, company, to_date, docstatus=["<", 2])
    groups = {}
    for row in statement.items if statement else ():
        key = row.item_code or row.description, row.uom, row.item_type, flt(row.sales_tax_rate)
        group = groups.setdefault(key, frappe._dict(row.as_dict(), amounts=defaultdict(float)))
        for stage in STAGES:
            group.amounts[VALUE, stage] += _get(row, stage, VALUE)
            group.amounts[QTY, stage] += _get(row, stage, QTY)
            group.amounts[TAX, stage] += _get(row, stage, TAX) + _get(row, stage, VAT)
    names = (*COLUMNS[ANNEX_H], *get_more_columns())
    return [
        get_line(
            names,
            company,
            dict(
                zip(
                    (name for name, _fieldtype in names),
                    (
                        str(number),
                        row.hs_code,
                        row.description,
                        map_uom(row.uom),
                        row.item_type,
                        *(
                            flt(row.amounts[measure, stage], QTY_PRECISION if measure == QTY else 2)
                            for measure in (VALUE, QTY, TAX)
                            for stage in STAGES
                        ),
                        format_rate(row.sales_tax_rate),
                    ),
                    strict=True,
                )
            ),
        )
        for number, row in enumerate(groups.values(), 1)
    ]


def get_more_columns():
    """What the notified form does not have, but FBR's portal asks for."""
    return ((_("Sales Tax Rate"), TEXT),)
