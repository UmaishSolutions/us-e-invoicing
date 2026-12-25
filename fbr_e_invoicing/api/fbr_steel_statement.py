"""The FBR Steel Statement: what a steel maker or a ship breaker has supplied in a month, and what they
must have produced at least. It is Annex-K of the sales tax return, SRO 918(I)/2019.

The Thirteenth Schedule to the Sales Tax Act says how much steel a unit of electricity makes, and how much
of a ship becomes plates and scrap. If that is more than what was supplied, tax is due on the difference as
well. In a later month with more supplies it is taken off again, but only within the same financial year.
"""

from collections import defaultdict

import frappe
from erpnext.accounts.utils import get_fiscal_year
from frappe import _
from frappe.utils import add_days, cint, cstr, flt, formatdate, getdate, month_diff

from fbr_e_invoicing.api.build_fbr_payload import get_scenario_id
from fbr_e_invoicing.api.fbr_annex import COUNT, NUMBER, TEXT, get_line
from fbr_e_invoicing.api.fbr_claims import write_down
from fbr_e_invoicing.api.fbr_customs import IMPORT, STANDARD_RATE, get_declared_items
from fbr_e_invoicing.api.fbr_monthly import get_previous, get_statement
from fbr_e_invoicing.api.fbr_reference import get_factor
from fbr_e_invoicing.api.fbr_stock_annexes import get_produced_items
from fbr_e_invoicing.fbr_e_invoicing.report.fbr_sales_tax_report.fbr_sales_tax_report import (
    get_data,
    get_federal_sales_tax,
)

STATEMENT = "FBR Steel Statement"
ANNEX_K, ANNEX_K_B, ANNEX_K_SHIPS = "Annex-K", "Annex-K Part B", "Annex-K Ships"
STEEL, SHIP_BREAKING = "SN003", "SN004"

BILLETS, INGOTS = "Billets", "Ingots and Bala"
BARS, OWN_BARS = "Bars from Purchased Billets", "Bars from Own Billets"
PLATES, SCRAP = "Ship Plates", "Other Re-Rollable Scrap"
TOTAL = "Total"
# FBR's own words for them, which are not translated
NAMES_ON_FORM = {
    BILLETS: "Steel billets",
    INGOTS: "Steel ingots/bala",
    BARS: "Steel bars and other long profiles (made from purchased billets/ingots)",
    OWN_BARS: "Steel bars and other long profiles (made from self-manufactured billets/ingots)",
    PLATES: "Ship-plates",
    SCRAP: "Other re-rollable scrap",
    TOTAL: TOTAL,
}
# Thirteenth Schedule: units of electricity for one metric ton. Those who make the billets need both.
UNITS = {BILLETS: 700, INGOTS: 700, BARS: 110, OWN_BARS: 700 + 110}
OF_SHIPS = (PLATES, SCRAP)
SHARE_OF_SHIP = 0.85
# The HS headings, and the names people give them
HEADINGS = {BILLETS: "7207", INGOTS: "7206"}
NAMES = {BILLETS: ("billet",), INGOTS: ("ingot", "bala")}
VESSELS_FOR_BREAKING = "8908"

# SRO 2402(I)/2025: the retail price of steel bars less Rs 1,500, and this part of it. The tax is in it.
DISCOUNT = 1500
MINIMUM_VALUES = {
    "value_of_bars": 1.0,
    "value_of_billets": 0.85,
    "value_of_ingots": 0.80,
    "value_of_plates": 0.75,
}
FIELDS_OF_PRODUCTS = {
    BILLETS: "value_of_billets",
    INGOTS: "value_of_ingots",
    BARS: "value_of_bars",
    OWN_BARS: "value_of_bars",
    PLATES: "value_of_plates",
    # FBR has fixed one only for that of copper recyclers, SRO 1829(I)/2026.
    SCRAP: "value_of_scrap",
}
# SRO 1245(I)/2026: what steel makers pay for each unit of electricity that they generate. Those who only
# roll steel were added by SRO 1664(I)/2026 at the end of September.
RATE_OF_OWN_POWER = 35
OWN_POWER_SINCE, OF_RE_ROLLERS_SINCE = "2026-07-01", "2026-10-01"
# STGO 31 of 2026: it is due on this day of the next month, before the return.
OWN_POWER_DUE_DAY = 5

# (name of the column, type)
COLUMNS = {
    ANNEX_K: (
        ("Ref.", TEXT),
        ("Description", TEXT),
        *((NAMES_ON_FORM[product], NUMBER) for product in (*UNITS, TOTAL)),
    ),
    ANNEX_K_B: (
        ("Ref.", TEXT),
        ("Description", TEXT),
        *((NAMES_ON_FORM[product], NUMBER) for product in (*OF_SHIPS, TOTAL)),
    ),
    ANNEX_K_SHIPS: (
        ("Ship No.", TEXT),
        ("GD Detail", TEXT),
        ("LDT (MT)", NUMBER),
        ("Period in months required for breaking (part of month to be treated as full month)", COUNT),
        ("Minimum Production for the month", NUMBER),
        ("Quantity adjustment for minimum production", NUMBER),
    ),
}
ROWS_OF_STEEL = {
    "A": "Electricity units consumed during month (kwh)",
    "B": "Quantity supplied (MT) (from Annex-C)",
    "C": "Higher of actual and minimum fixed value of supplies (Rs.) (from Annex-C)",
    "D": "Output tax payable on C (Rs.) (From Annex-C)",
    "E": "Presumptive electricity consumed on supplies made (kwh)",
    "F": "Excess of actual declared electricity consumption over presumptive (kwh)",
    "G": "Apportionment of excess electricity at F (kwh)",
    "H": "Quantity adjustment against electricity at G (MT)",
    "I": "Minimum Value of quantity in H (Rs.)",
    "J": "Output tax payable on value at I (Rs.)",
    "K": "Accumulated adjustment brought forward (Rs.)",
    "L": "Adjustment in Column 19 of return",
    "M": "Accumulated adjustment carried forward (Rs.)",
}
ROWS_OF_SHIPS = {
    "N": "Quantity supplied (MT) (from Annex-C)",
    "O": "Higher of actual and minimum fixed value of supplies (Rs.) (from Annex-C)",
    "P": "Output tax payable on O (Rs.) (from Annex-C)",
    "U": "Minimum Production for the month",
    "V": "Quantity adjustment for minimum production",
    "W": "Apportioned quantity adjustment",
    # The form names AA and AB here, but the rows below them do not have a quantity.
    "X": "Minimum Value of quantity in W (Rs.)",
    "Y": "Output tax payable on value at X (Rs.)",
    "Z": "Accumulated adjustment brought forward (Rs.)",
    "AA": "Adjustment in Column 20",
    "AB": "Accumulated adjustment carried forward (Rs.)",
}
# The rows in kWh and in metric tons. The others are in rupees.
QUANTITIES = ("A", "B", "E", "F", "G", "H", "N", "U", "V", "W")


# ============================================================
# WORKING IT OUT
# ============================================================


def calculate(doc, before=None):
    """The amounts of the rows and the totals. `before`: the document as it was saved last"""
    set_minimum_values(doc, before)
    for row in doc.supplies:
        row.minimum_value = flt(flt(row.quantity) * flt(doc.get(FIELDS_OF_PRODUCTS[row.product])), 2)
        # Of goods that came back, the same was given back that was charged before.
        higher = max(row.value, row.minimum_value, key=lambda amount: abs(flt(amount)))
        row.tax = flt(flt(higher) * STANDARD_RATE / 100, 2)
    for row in doc.meters:
        if cint(row.is_own):
            row.additional_tax = flt(flt(row.units) * flt(doc.own_power_rate), 2)
    steel, ships = get_steel(doc), get_ships(doc)
    production = _get_production(doc)
    adjusted = ships.get("V", {}).get(TOTAL, 0.0)
    for row in doc.ships:
        row.minimum_production = flt(production[row.idx], 3)
        share = production[row.idx] / sum(production.values()) if any(production.values()) else 0
        row.quantity_adjustment = flt(adjusted * share, 3)
    doc.update(
        {
            "adjustment": steel.get("L", {}).get(TOTAL, 0.0),
            "carried_forward": steel.get("M", {}).get(TOTAL, 0.0),
            "ship_adjustment": ships.get("AA", {}).get(TOTAL, 0.0),
            "ship_carried_forward": ships.get("AB", {}).get(TOTAL, 0.0),
            "own_power_tax": flt(sum(flt(row.additional_tax) for row in doc.meters if cint(row.is_own)), 2),
            "grid_power_tax": flt(
                sum(flt(row.additional_tax) for row in doc.meters if not cint(row.is_own)), 2
            ),
        }
    )


def set_minimum_values(doc, before=None):
    """Those that follow from the price of steel bars. What somebody has entered stays."""
    if not flt(doc.bar_price):
        return
    for fieldname, part in MINIMUM_VALUES.items():
        value = flt(doc.get(fieldname))
        if not value or (before and value == _get_minimum_value(before.bar_price, part)):
            doc.set(fieldname, _get_minimum_value(doc.bar_price, part))


def _get_minimum_value(bar_price, part):
    """For a metric ton, without sales tax"""
    return flt((flt(bar_price) - DISCOUNT) * part * 100 / (100 + STANDARD_RATE), 2)


def get_steel(doc):
    """Part A: {reference on the form: {product or total: amount}}"""
    units = sum(flt(row.units) for row in doc.meters)
    quantities = _add_up(doc, UNITS, "quantity", 3)
    if not (units or any(quantities.values()) or flt(doc.brought_forward)):
        return {}
    presumptive = {product: quantity * UNITS[product] for product, quantity in quantities.items()}
    excess = units - sum(presumptive.values())
    shares = _get_shares(presumptive, doc.main_product)
    apportioned = {product: excess * shares[product] for product in UNITS}
    adjusted = {product: apportioned[product] / UNITS[product] for product in UNITS}
    return {
        "A": {TOTAL: units},
        "B": quantities,
        "C": _get_higher_values(doc, UNITS),
        "D": _add_up(doc, UNITS, "tax"),
        "E": _with_total(presumptive, 3),
        "F": {TOTAL: flt(excess, 3)},
        "G": _with_total(apportioned, 3),
        "H": _with_total(adjusted, 3),
        **_get_adjustment(doc, adjusted, flt(doc.brought_forward), "IJKLM"),
    }


def get_ships(doc):
    """Part B, the same for what is made of ships"""
    quantities = _add_up(doc, OF_SHIPS, "quantity", 3)
    production = sum(_get_production(doc).values())
    if not (production or any(quantities.values()) or flt(doc.ship_brought_forward)):
        return {}
    excess = production - sum(quantities.values())
    shares = _get_shares(quantities, PLATES)
    adjusted = {product: excess * shares[product] for product in OF_SHIPS}
    return {
        "N": _with_total(quantities, 3),
        "O": _with_total(_get_higher_values(doc, OF_SHIPS)),
        "P": _with_total(_add_up(doc, OF_SHIPS, "tax")),
        "U": {TOTAL: flt(production, 3)},
        "V": {TOTAL: flt(excess, 3)},
        "W": _with_total(adjusted, 3),
        **_get_adjustment(doc, adjusted, flt(doc.ship_brought_forward), ("X", "Y", "Z", "AA", "AB")),
    }


def _add_up(doc, products, fieldname, precision=2):
    amounts = dict.fromkeys(products, 0.0)
    for row in doc.supplies:
        if row.product in amounts:
            amounts[row.product] += flt(row.get(fieldname))
    return {product: flt(amount, precision) for product, amount in amounts.items()}


def _get_higher_values(doc, products):
    taxes = _add_up(doc, products, "tax")
    return {product: flt(tax * 100 / STANDARD_RATE, 2) for product, tax in taxes.items()}


def _with_total(amounts, precision=2):
    amounts = {product: flt(amount, precision) + 0.0 for product, amount in amounts.items()}
    return {**amounts, TOTAL: flt(sum(amounts.values()), precision)}


def _get_shares(amounts, otherwise):
    """How much of all each product is. `otherwise`: the one that counts if nothing was supplied"""
    amounts = {product: max(amount, 0.0) for product, amount in amounts.items()}
    total = sum(amounts.values())
    if total:
        return {product: amount / total for product, amount in amounts.items()}
    return {product: float(product == otherwise) for product in amounts}


def _get_adjustment(doc, quantities, brought_forward, references):
    """The last five rows. Not more is given back than was paid too much before."""
    values = {
        product: quantity * flt(doc.get(FIELDS_OF_PRODUCTS[product]))
        for product, quantity in quantities.items()
    }
    taxes = _with_total({product: value * STANDARD_RATE / 100 for product, value in values.items()})
    carried_forward = max(flt(brought_forward + taxes[TOTAL], 2), 0.0)
    rows = (
        _with_total(values),
        taxes,
        {TOTAL: flt(brought_forward, 2)},
        {TOTAL: flt(carried_forward - brought_forward, 2)},
        {TOTAL: carried_forward},
    )
    return dict(zip(references, rows, strict=True))


def _get_production(doc):
    """{number of the row: metric tons} that each ship must have become in this month"""
    return {
        row.idx: SHARE_OF_SHIP * flt(row.ldt) / cint(row.months) if _is_under_breakage(row, doc) else 0.0
        for row in doc.ships
    }


def _is_under_breakage(row, doc):
    if not (cint(row.months) and row.first_month):
        return False
    # 1 in the first month itself
    months = month_diff(doc.to_date, row.first_month)
    return 1 <= months <= cint(row.months)


# ============================================================
# FROM THE BOOKS
# ============================================================


def _get_statement_before(doc):
    previous = get_previous(STATEMENT, doc.company, doc.from_date)
    return previous and frappe.get_doc(STATEMENT, previous.name)


def fill(doc):
    """The supplies of the month. A new statement also gets the ships."""
    previous, notes = _get_statement_before(doc), doc.get_open_notes()
    _fill_supplies(doc, previous, _get_products_made(doc.company), notes)
    if doc.is_new():
        _fill_ships(doc, previous, notes)
    doc.fill_notes, doc.fingerprint = "\n".join(notes), get_fingerprint(doc)


def begin(doc):
    """What a new statement knows from the one before"""
    set_brought_forward(doc)
    previous = _get_statement_before(doc)
    if not doc.main_product:
        makes = _get_products_made(doc.company)
        doc.main_product = (previous and previous.main_product) or (makes[0] if makes else BARS)
    if not doc.meters and previous:
        for row in previous.meters:
            doc.append("meters", {"consumer_no": row.consumer_no, "is_own": row.is_own})
    if not doc.own_power_rate:
        doc.own_power_rate = _get_power_rate(doc, previous)


def _get_power_rate(doc, previous):
    """The one of the statement before, unless there was no such tax yet"""
    since = getdate(OF_RE_ROLLERS_SINCE if doc.main_product == BARS else OWN_POWER_SINCE)
    if previous and getdate(previous.from_date) >= since:
        return previous.own_power_rate
    return RATE_OF_OWN_POWER if getdate(doc.from_date) >= since else 0


def _fill_supplies(doc, previous, makes, notes):
    known = {row.item_code or row.description: row.product for row in (previous.supplies if previous else ())}
    groups, unknown, exported = {}, set(), set()
    for row, scenario in _get_sales(doc):
        name = row.item_code or row.item_name
        if row.abroad:
            exported.add(row.item_name)
            continue
        tonnes = get_tonnes(row)
        if tonnes is None:
            unknown.add(row.item_name)
        # Each price has a row of its own: some can be below the minimum value.
        price = flt(row.value / tonnes, 0) if tonnes else 0
        group = groups.setdefault(
            (name, price),
            {
                "item_code": row.item_code,
                "description": row.item_name,
                "product": known.get(name) or guess_product(row, scenario, makes),
                "quantity": 0.0,
                "value": 0.0,
                "sales_tax": 0.0,
            },
        )
        group["quantity"] += tonnes or 0.0
        group["value"] += row.value
        group["sales_tax"] += get_federal_sales_tax(row)
    doc.set("supplies", [])
    for key in sorted(groups, key=lambda key: (cstr(key[0]), key[1])):
        doc.append("supplies", groups[key])
    if unknown:
        notes.append(
            _(
                "ERPNext does not know how heavy these are: {0}. Enter their quantity in metric tons, or give "
                "the Item a conversion factor for kilograms."
            ).format(", ".join(sorted(unknown)))
        )
    if exported:
        notes.append(
            _("Left out, because Annex-C does not have exports: {0}.").format(", ".join(sorted(exported)))
        )


def _get_sales(doc):
    """[(row of the FBR Sales Tax Report, scenario)] of what this annex is about"""
    filters = frappe._dict(company=doc.company, from_date=doc.from_date, to_date=doc.to_date)
    rows = [(row, get_scenario_id(row.sale_type)) for row in get_data(filters, ignore_permissions=True)]
    return [(row, scenario) for row, scenario in rows if scenario in (STEEL, SHIP_BREAKING)]


def get_tonnes(row):
    """The quantity of a sale in metric tons, None if neither the unit nor the Item tells."""
    if factor := get_factor(row.uom, "MT"):
        return row.qty * factor
    if not row.item_code:
        return None
    item = frappe.get_cached_doc("Item", row.item_code)
    in_stock_units = {item.stock_uom: 1.0, **{line.uom: flt(line.conversion_factor) for line in item.uoms}}
    for uom, stock_units in in_stock_units.items():
        factor = get_factor(uom, "MT")
        if factor and stock_units and row.uom in in_stock_units:
            return row.qty * in_stock_units[row.uom] / stock_units * factor
    return None


def guess_product(row, scenario, makes):
    """The next statement takes over what people have chosen."""
    if scenario == SHIP_BREAKING:
        return PLATES if "plate" in cstr(row.item_name).casefold() else SCRAP
    if product := _get_semi_finished(row.hs_code, row.item_name):
        return product
    return OWN_BARS if makes else BARS


def _get_semi_finished(hs_code, name):
    name = cstr(name).casefold()
    for product, heading in HEADINGS.items():
        if cstr(hs_code).startswith(heading) or any(word in name for word in NAMES[product]):
            return product
    return None


def _get_products_made(company):
    """Which of billets and ingots the Company makes itself"""
    names = sorted(get_produced_items(company))
    items = frappe.get_all("Item", filters={"name": ["in", names]}, fields=["item_name", "custom_hs_code"])
    found = {_get_semi_finished(item.custom_hs_code, item.item_name) for item in items}
    return [product for product in HEADINGS if product in found]


def _fill_ships(doc, previous, notes):
    """Those that are still being broken, and those that the customs have cleared since."""
    known = {row.gd_detail for row in doc.ships}
    for row in previous.ships if previous else ():
        if row.gd_detail not in known and _is_under_breakage(row, doc):
            doc.append(
                "ships",
                {
                    fieldname: row.get(fieldname)
                    for fieldname in ("ship_no", "collectorate", "gd_detail", "ldt", "months", "first_month")
                },
            )
            known.add(row.gd_detail)
    new = []
    for row in get_declared_items(doc.company, doc.from_date, doc.to_date, IMPORT, ignore_permissions=True):
        if not cstr(row.hs_code).startswith(VESSELS_FOR_BREAKING) or row.gd_no in known:
            continue
        doc.append(
            "ships",
            {
                "ship_no": row.description,
                "collectorate": row.collectorate,
                "gd_detail": row.gd_no,
                "ldt": flt(row.qty) * (get_factor(row.uom, "MT") or 1.0),
                "months": 1,
                "first_month": doc.from_date,
            },
        )
        new.append(row.description)
    if new:
        notes.append(
            _("Enter how many months it takes to break these ships, and check their weight: {0}.").format(
                ", ".join(new)
            )
        )


def set_brought_forward(doc):
    """From the statement before, but only within the same financial year."""
    previous = get_previous(STATEMENT, doc.company, doc.from_date, "carried_forward", "ship_carried_forward")
    if not previous or not is_same_year(previous.to_date, doc.to_date, doc.company):
        return
    for fieldname, source in (
        ("brought_forward", "carried_forward"),
        ("ship_brought_forward", "ship_carried_forward"),
    ):
        if not flt(doc.get(fieldname)):
            doc.set(fieldname, previous[source])


def is_same_year(date, other, company):
    """The financial year of the Company, or that from July to June if ERPNext has none."""
    years = [
        get_fiscal_year(day, company=company, raise_on_missing=False) or _get_tax_year(day)
        for day in (date, other)
    ]
    return years[0] == years[1]


def _get_tax_year(date):
    date = getdate(date)
    return date.year + (date.month > 6)


def get_fingerprint(doc):
    """Changes with the steel that was sold in the month."""
    sales = [row for row, _scenario in _get_sales(doc)]
    return write_down([len(sales), sum(row.qty for row in sales), sum(row.value for row in sales)])


def get_notes(doc):
    """What to look at. It is about what was entered, so it is worked out each time."""
    notes = cstr(doc.fill_notes).splitlines()
    steel = get_steel(doc)
    if steel and not steel["A"][TOTAL]:
        notes.append(_("Enter the units that the meters have counted in this month."))
    if not flt(doc.bar_price):
        notes.append(
            _(
                "Enter the retail price of steel bars from the Pakistan Bureau of Statistics. The minimum values "
                "follow from it, SRO 2402(I)/2025."
            )
        )
    missing = defaultdict(float)
    for row in doc.supplies:
        missing[row.description] += flt(row.tax) - flt(row.sales_tax)
    names = [name for name, amount in missing.items() if amount >= 1]
    if names:
        notes.append(
            _(
                "The minimum value is higher than what was charged for: {0}. {1} of sales tax is missing on the "
                "invoices."
            ).format(", ".join(names), doc.format_amount(sum(missing[name] for name in names)))
        )
    if flt(doc.own_power_tax) and not doc.own_power_cpr:
        due_date = add_days(doc.to_date, OWN_POWER_DUE_DAY)
        notes.append(
            _(
                "Pay {0} of tax on your own generation by {1}, with the special PSID that FBR has for it. Then "
                "enter the CPR No: without it, the return cannot have this tax in rows {2} and {3}."
            ).format(doc.format_amount(doc.own_power_tax), formatdate(due_date), "23c", "1a")
        )
    return notes


# ============================================================
# FOR THE RETURN
# ============================================================


def _get_amounts(company, from_date, docstatus):
    """The amounts of the statement of this month that belong in the return"""
    filters = {"company": company, "from_date": from_date, "docstatus": docstatus}
    fields = ["adjustment", "ship_adjustment", "own_power_tax", "grid_power_tax"]
    statement = frappe.db.get_value(
        STATEMENT, filters, ["name", "docstatus", "own_power_cpr", *fields], as_dict=True
    )
    if statement:
        # STGO 31 of 2026: nothing of it is in the return before it is paid.
        statement.paid_power_tax = flt(statement.own_power_tax) if statement.own_power_cpr else 0.0
    return statement


def add_to_return(doc, sales, add, notes):
    """Rows 19 and 20 of an FBR Sales Tax Return, and rows 1a and 23c."""
    statement = _get_amounts(doc.company, doc.from_date, ["<", 2])
    if statement and statement.docstatus:
        add("19", 0, flt(statement.adjustment))
        add("20", 0, flt(statement.ship_adjustment))
        # What was paid for the power that they generate is in both rows: it is an advance on the output
        # tax. That on the power they buy is on the electricity bill, and so in row 1 already.
        add("23c", 0, statement.paid_power_tax)
        add("1a", 0, statement.paid_power_tax + flt(statement.grid_power_tax))
        add("1", 0, -flt(statement.grid_power_tax))
        _add_notes_on_power(doc, statement, notes)
    elif statement:
        notes.append(
            _("{0} is still a draft. Submit it, and this return takes rows {1} and {2} from it.").format(
                statement.name, 19, 20
            )
        )
    elif any(get_scenario_id(row.sale_type) in (STEEL, SHIP_BREAKING) for row in sales):
        notes.append(
            _(
                "Steel makers and ship breakers need Annex-K. Create an FBR Steel Statement for this month: it "
                "works out the minimum production, and rows {0} and {1}."
            ).format(19, 20)
        )
    elif frappe.db.exists(
        STATEMENT, {"company": doc.company, "docstatus": 1, "from_date": ["<", doc.from_date]}
    ):
        notes.append(
            _(
                "The earlier months have an FBR Steel Statement, this one has none. Electricity counts in months "
                "without sales as well."
            )
        )


def _add_notes_on_power(doc, statement, notes):
    amount = doc.format_amount(statement.own_power_tax)
    if statement.paid_power_tax:
        notes.append(
            _(
                "{0} of the balance in row {1} is tax on your own generation of electricity. You have paid it "
                "already, with the CPR {2}."
            ).format(amount, 37, statement.own_power_cpr)
        )
    elif flt(statement.own_power_tax):
        notes.append(
            _(
                "Rows {0} and {1} do not have the {2} of tax on your own generation of electricity: FBR takes it "
                "only once it is paid with its special PSID, STGO 31 of 2026. Enter the CPR No in {3}."
            ).format("1a", "23c", amount, statement.name)
        )


def get_amounts_of_return(company, from_date):
    """What the return takes from the statement of this month"""
    statement = _get_amounts(company, from_date, 1)
    if not statement:
        return []
    return [
        statement.adjustment,
        statement.ship_adjustment,
        statement.paid_power_tax,
        statement.grid_power_tax,
    ]


def is_used(company):
    """Whether the Company makes steel or breaks ships, as far as ERPNext knows."""
    if frappe.db.exists(STATEMENT, {"company": company}):
        return True
    sale_types = frappe.get_all(
        "FBR Sale Type", filters={"scenario_id": ["in", [STEEL, SHIP_BREAKING]]}, pluck="name"
    )
    return bool(
        sale_types and frappe.db.exists("Item", {"custom_sale_type": ["in", sale_types], "disabled": 0})
    )


# ============================================================
# ANNEX-K
# ============================================================


def get_parts(doc):
    """Both parts for the form, each with the products that have an amount: [{names, rows}]"""
    parts = []
    for products, descriptions, rows in (
        (UNITS, ROWS_OF_STEEL, get_steel(doc)),
        (OF_SHIPS, ROWS_OF_SHIPS, get_ships(doc)),
    ):
        if not rows:
            continue
        names = [product for product in products if any(row.get(product) for row in rows.values())]
        names.append(TOTAL)
        lines = [
            {
                "reference": reference,
                "description": description,
                "is_money": reference not in QUANTITIES,
                "amounts": [rows[reference].get(name) for name in names],
            }
            for reference, description in descriptions.items()
        ]
        parts.append({"names": names, "rows": lines})
    return parts


def get_annex_k(company, from_date, to_date):
    """Part A. Each meter has a line before the total."""
    statement = get_statement(STATEMENT, company, to_date, docstatus=["<", 2])
    rows = statement and get_steel(statement)
    if not rows:
        return []
    names = COLUMNS[ANNEX_K]
    meters = [
        get_line(
            names,
            company,
            {
                "Ref.": f"A{row.idx}",
                "Description": f"Consumer number of Electricity Meter: {row.consumer_no}",
                TOTAL: flt(row.units),
            },
        )
        for row in statement.meters
    ]
    return meters + _get_lines(names, company, ROWS_OF_STEEL, rows)


def get_annex_k_b(company, from_date, to_date):
    statement = get_statement(STATEMENT, company, to_date, docstatus=["<", 2])
    rows = statement and get_ships(statement)
    return _get_lines(COLUMNS[ANNEX_K_B], company, ROWS_OF_SHIPS, rows) if rows else []


def _get_lines(names, company, descriptions, rows):
    lines = []
    for reference, description in descriptions.items():
        amounts = {NAMES_ON_FORM[name]: amount for name, amount in rows[reference].items()}
        line = get_line(names, company, {"Ref.": reference, "Description": description, **amounts})
        lines.append({**line, "is_money": reference not in QUANTITIES})
    return lines


def get_annex_k_ships(company, from_date, to_date):
    """Rows Q to V of Part B, where the form has a column for each ship."""
    statement = get_statement(STATEMENT, company, to_date, docstatus=["<", 2])
    names = COLUMNS[ANNEX_K_SHIPS]
    return [
        get_line(
            names,
            company,
            dict(
                zip(
                    (name for name, _fieldtype in names),
                    (
                        row.ship_no,
                        ", ".join(part for part in (row.gd_detail, row.collectorate) if part),
                        flt(row.ldt),
                        cint(row.months),
                        flt(row.minimum_production),
                        flt(row.quantity_adjustment),
                    ),
                    strict=True,
                )
            ),
        )
        for row in (statement.ships if statement else ())
    ]
