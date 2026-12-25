"""Five annexes of the sales tax return about what is not sales tax on goods, with the columns that the
Sales Tax Rules, 2006 give them:

- E and E1 (federal excise duty, and that on natural gas) and G (arrears), SRO 757(I)/2016
- L (petroleum levy and climate support levy), SRO 800(I)/2026
- P (services by province), SRO 757(I)/2016

What no invoice says is entered on the FBR Sales Tax Return: the arrears, and the duty on inputs.
"""

from collections import defaultdict

import frappe
from frappe.utils import cint, cstr, flt

from fbr_e_invoicing.api.build_fbr_payload import (
    format_rate,
    get_in_sales_tax_mode,
    get_name_at_fbr,
    get_scenario_id,
)
from fbr_e_invoicing.api.fbr_annex import DATE, MONEY, NUMBER, TEXT, get_line
from fbr_e_invoicing.api.fbr_customs import is_goods
from fbr_e_invoicing.api.fbr_dashboard import RETURN
from fbr_e_invoicing.api.fbr_more_annexes import PARTY, get_party, put_below
from fbr_e_invoicing.api.fbr_reference import get_factor, map_uom, normalise_province
from fbr_e_invoicing.api.fbr_stock_annexes import EXEMPT, ZERO_RATED, get_kind_of_sale
from fbr_e_invoicing.api.fbr_tax import FED, SALES_TAX, classify_output_tax, get_template_rates
from fbr_e_invoicing.api.fbr_withheld_sales_tax import LAST_CHAPTER_OF_GOODS
from fbr_e_invoicing.fbr_e_invoicing.report.fbr_sales_tax_report.fbr_sales_tax_report import (
    SERVICES,
    get_data,
    get_excise_duty,
    get_federal_sales_tax,
)

ANNEX_E, ANNEX_E1, ANNEX_G = "Annex-E", "Annex-E1", "Annex-G"
ANNEX_L, ANNEX_P = "Annex-L", "Annex-P"
BUYER, DOCUMENT = "Particulars of the buyer", "Document"
# FBR's own words, which are not translated: (name of the column, type)
COLUMNS = {
    ANNEX_E: (
        ("Sr.", TEXT),
        ("Type", TEXT),
        ("Description of Goods/Services", TEXT),
        ("UoM", TEXT),
        ("Price/Unit", MONEY),
        ("Quantity", NUMBER),
        ("Value", MONEY),
        ("Duty Rate", TEXT),
        ("FED", MONEY),
    ),
    ANNEX_E1: (
        ("Sr.", TEXT),
        ("Name of Well", TEXT),
        ("Location/City", TEXT),
        ("Province", TEXT),
        ("UoM", TEXT),
        ("Quantity", NUMBER),
        ("Rate", NUMBER),
        ("FED Paid", MONEY),
    ),
    ANNEX_G: (
        ("Sr.", TEXT),
        ("Type", TEXT),
        ("Details", TEXT),
        ("Tax Period", TEXT),
        ("Amount", MONEY),
    ),
    ANNEX_L: (
        ("Sr No", TEXT),
        *put_below(BUYER, PARTY),
        ("Sale Origination Province", TEXT),
        *put_below(
            DOCUMENT,
            (("Type", TEXT), ("Number", TEXT), ("Date", DATE), ("HS code", TEXT), ("Description", TEXT)),
        ),
        ("Sale Type", TEXT),
        ("Quantity (liters)", NUMBER),
        ("UoM (liters)", TEXT),
        ("Value of Sales", MONEY),
        ("Rate of PDL", NUMBER),
        ("Amount of PDL", MONEY),
        ("Rate of CSL", NUMBER),
        ("Amount of CSL", MONEY),
        ("SRO Schedule No", TEXT),
        ("Item No", TEXT),
    ),
    ANNEX_P: (
        ("Sr.", TEXT),
        ("Province/Area from which service is provided", TEXT),
        ("Value of Services excluding Sales Tax", MONEY),
        ("Sales Tax Charged", MONEY),
        ("% age", TEXT),
    ),
}
# The rows of Annex-E below the goods and services themselves
EXCISE_ROWS = {
    "1": "Total Federal Excise Duty (Goods & Services)",
    "2": "Federal Excise Duty on Natural Gas supplied (Annex-E1)",
    "3": "Excisable goods exported",
    "4": "Zero-rated supplies",
    "5": "Exempt supplies",
    "6": "(-) FED paid on goods used in manufacturing of Goods supplied for domestic consumption",
    "7": "Payable FED - Add 1 to 5 minus 6 (ignore negative value)",
    "8": "(-) FED paid on goods used in manufacturing of Goods exported (drawback)",
    "9": "FED Drawback [if (7 - 8) < 0 then (8 - 7) otherwise 0]",
    "10": "Arrears (a + b + c + d)",
    "10a": "Principal Amount",
    "10b": "Default Surcharge",
    "10c": "Penalty",
    "10d": "Others (Specify)",
    "11": "Total FED Payable [if (7 - 8) > 0 then (7 - 8 + 10) otherwise 10]",
}
# How the arrears are told apart, in both annexes, and their rows in Annex-E
ARREARS = {"Principal Amount": "10a", "Default Surcharge": "10b", "Penalty": "10c", "Others": "10d"}
NATURAL_GAS = "2711.21"
PETROLEUM_PRODUCTS = "SN012"
SERVICE_SCENARIOS = {"SN018", "SN019"}
AREAS = {
    "BALOCHISTAN": "Balochistan",
    "KHYBER PAKHTUNKHWA": "Khyber Pakhtunkhwa",
    "PUNJAB": "Punjab",
    "SINDH": "Sindh",
    "CAPITAL TERRITORY": "Capital Territory & Others",
    "AZAD JAMMU AND KASHMIR": "Azad Jammu and Kashmir",
    "GILGIT BALTISTAN": "Gilgit-Baltistan",
}


def _get_sales(company, from_date, to_date):
    """The rows of the FBR Sales Tax Report. What has no province of its own was sold in that of the Company."""
    rows = get_data(frappe._dict(company=company, from_date=from_date, to_date=to_date))
    province = normalise_province(frappe.get_cached_value("Company", company, "custom_province"))
    for row in rows:
        row.seller_province = row.seller_province or province
    return rows


# ============================================================
# FEDERAL EXCISE DUTY
# ============================================================


def is_natural_gas(row):
    return cstr(row.hs_code).startswith(NATURAL_GAS)


def settle_excise_duty(duty, on_inputs, on_exports, arrears):
    """Rows 7, 9 and 11 of Annex-E. `on_inputs` and `on_exports`: the duty that is on the inputs already, of
    goods sold in Pakistan and of exports, section 6 of the Federal Excise Act."""
    payable = max(flt(duty - on_inputs, 2), 0)
    left = flt(payable - on_exports, 2)
    return payable, max(-left, 0), flt(max(left, 0) + arrears, 2)


def get_annex_e(company, from_date, to_date):
    sales = _get_sales(company, from_date, to_date)
    taxed = [row for row in sales if get_excise_duty(row) and not is_natural_gas(row)]
    lines = [
        {
            "Sr.": _get_roman(number),
            "Type": "Goods" if is_goods(row.item_code) else "Services",
            "Description of Goods/Services": row.item_name,
            "UoM": map_uom(row.uom),
            "Price/Unit": flt(row.value / row.qty, 2) if row.qty else None,
            "Quantity": row.qty,
            "Value": row.value,
            "Duty Rate": row.rate,
            "FED": row.duty,
        }
        for number, row in enumerate(_get_groups(taxed), 1)
    ]

    totals = {row: {"FED": 0.0} for row in EXCISE_ROWS}
    totals["1"].update({"Value": sum(row.value for row in taxed), "FED": sum(map_duty(taxed))})
    gas = [row for row in sales if get_excise_duty(row) and is_natural_gas(row)]
    totals["2"].update({"Quantity": sum(row.qty for row in gas), "FED": sum(map_duty(gas))})
    for row, value in _get_supplies_without_duty(sales, {row.item_code for row in taxed}).items():
        totals[row] = {"Value": value}
    entered = get_entered(company, from_date, to_date)
    totals["6"]["FED"], totals["8"]["FED"] = entered.fed_on_inputs, entered.fed_on_exports
    for arrear in entered.arrears:
        if arrear.tax == FED:
            totals[ARREARS[arrear.type]]["FED"] += flt(arrear.amount)
            totals["10"]["FED"] += flt(arrear.amount)
    totals["7"]["FED"], totals["9"]["FED"], totals["11"]["FED"] = settle_excise_duty(
        totals["1"]["FED"] + totals["2"]["FED"],
        entered.fed_on_inputs,
        entered.fed_on_exports,
        totals["10"]["FED"],
    )

    result = []
    for row, description in EXCISE_ROWS.items():
        result.append({"Sr.": row, "Description of Goods/Services": description, **totals[row]})
        if row == "1":
            result.extend(lines)
    return [get_line(COLUMNS[ANNEX_E], company, values) for values in result]


def map_duty(rows):
    return [get_excise_duty(row) for row in rows]


def _get_roman(number):
    """i, ii, iii, as the form counts these lines"""
    text = ""
    for value, letters in ((100, "c"), (90, "xc"), (50, "l"), (40, "xl"), (10, "x"), (9, "ix"), (5, "v")):
        text += letters * (number // value)
        number %= value
    return text + ("iv" if number == 4 else "i" * number)


def _get_groups(rows):
    """One line for each item, unit and rate."""
    groups = {}
    for row in rows:
        rate = format_rate(row.fed_rate) if row.fed_rate else _get_rate_per_unit(row)
        key = row.item_code or row.item_name, row.uom, rate
        group = groups.setdefault(key, frappe._dict(row, rate=rate, qty=0.0, value=0.0, duty=0.0))
        group.qty += flt(row.qty)
        group.value += flt(row.value)
        group.duty += get_excise_duty(row)
    return sorted(groups.values(), key=lambda group: (cstr(group.item_name), cstr(group.rate)))


def _get_rate_per_unit(row):
    return f"Rs. {flt(get_excise_duty(row) / row.qty, 2):g} / {map_uom(row.uom)}" if row.qty else ""


def _get_supplies_without_duty(sales, taxed):
    """{row of the annex: value} of excisable goods that were exported, zero-rated or exempt. `taxed`: the
    items that were sold with duty"""
    values, excisable = dict.fromkeys(("3", "4", "5"), 0.0), dict.fromkeys(taxed, True)
    for row in sales:
        if flt(row.fed) or not row.item_code:
            continue
        if row.item_code not in excisable:
            excisable[row.item_code] = _has_duty(row.item_code)
        kind = get_kind_of_sale(row.sale_type)
        if not excisable[row.item_code]:
            continue
        if row.abroad:
            values["3"] += row.value
        elif kind in (ZERO_RATED, EXEMPT):
            values["4" if kind == ZERO_RATED else "5"] += row.value
    return values


def _has_duty(item_code):
    """Whether one of the tax templates of an item has excise duty that is not collected as sales tax."""
    item = frappe.get_cached_doc("Item", item_code)
    return any(
        get_in_sales_tax_mode(item.custom_sale_type, rate) != rate
        for rate in (
            get_template_rates(row.item_tax_template, classify_output_tax)[FED] for row in item.taxes
        )
        if rate
    )


def get_annex_e1(company, from_date, to_date):
    """Where the well is stays empty: only the company knows."""
    sales = _get_sales(company, from_date, to_date)
    groups = _get_groups([row for row in sales if get_excise_duty(row) and is_natural_gas(row)])
    return [
        get_line(
            COLUMNS[ANNEX_E1],
            company,
            {
                "Sr.": str(number),
                "Name of Well": row.item_name,
                "Province": AREAS.get(row.seller_province),
                "UoM": map_uom(row.uom),
                "Quantity": row.qty,
                "Rate": flt(row.duty / row.qty, 4) if row.qty else None,
                "FED Paid": row.duty,
            },
        )
        for number, row in enumerate(groups, 1)
    ]


# ============================================================
# WHAT IS ENTERED ON THE RETURN
# ============================================================


def get_entered(company, from_date, to_date):
    """The arrears of the returns for the months of a period, and the excise duty on inputs."""
    entered = frappe._dict(fed_on_inputs=0.0, fed_on_exports=0.0, arrears=[])
    names = []
    for row in frappe.get_all(
        RETURN,
        filters={
            "company": company,
            "docstatus": ["<", 2],
            "from_date": ["<=", to_date],
            "to_date": [">=", from_date],
        },
        fields=["name", "fed_on_inputs", "fed_on_exports"],
    ):
        names.append(row.name)
        entered.fed_on_inputs += flt(row.fed_on_inputs)
        entered.fed_on_exports += flt(row.fed_on_exports)
    entered.arrears = frappe.get_all(
        "FBR Sales Tax Return Arrear",
        filters={"parenttype": RETURN, "parent": ["in", names]},
        fields=["tax", "type", "details", "tax_period", "amount"],
        order_by="parent asc, idx asc",
    )
    return entered


def get_annex_g(company, from_date, to_date):
    lines = []
    for row in get_entered(company, from_date, to_date).arrears:
        if row.tax != SALES_TAX:
            continue
        values = {
            "Sr.": str(len(lines) + 1),
            "Type": row.type,
            "Details": row.details,
            "Tax Period": f"{row.tax_period:%Y%m}" if row.tax_period else "",
            "Amount": row.amount,
        }
        lines.append(get_line(COLUMNS[ANNEX_G], company, values))
    return lines


# ============================================================
# PETROLEUM PRODUCTS
# ============================================================


def get_annex_l(company, from_date, to_date):
    """One line for each item. The levies go by the liter."""
    lines = []
    for row in _get_sales(company, from_date, to_date):
        has_levy = row.petroleum_levy or row.climate_levy
        if row.abroad or not (has_levy or get_scenario_id(row.sale_type) == PETROLEUM_PRODUCTS):
            continue
        factor = get_factor(row.uom, "Liter")
        liters = flt(row.qty * factor, 3) if factor else None
        values = {
            "Sr No": str(len(lines) + 1),
            **{
                f"{BUYER}: {name}": value
                for name, value in get_party(row.buyer_tax_id, row.customer_name, row.registration).items()
            },
            "Sale Origination Province": row.seller_province,
            f"{DOCUMENT}: Type": row.kind,
            f"{DOCUMENT}: Number": row.fbr_invoice_number or row.name,
            f"{DOCUMENT}: Date": row.posting_date,
            f"{DOCUMENT}: HS code": row.hs_code,
            f"{DOCUMENT}: Description": row.item_name,
            "Sale Type": get_name_at_fbr(row.sale_type),
            "Quantity (liters)": liters if factor else row.qty,
            "UoM (liters)": "Liter" if factor else map_uom(row.uom),
            "Value of Sales": row.value,
            "Rate of PDL": flt(row.petroleum_levy / liters, 4) if liters else None,
            "Amount of PDL": row.petroleum_levy,
            "Rate of CSL": flt(row.climate_levy / liters, 4) if liters else None,
            "Amount of CSL": row.climate_levy,
            "SRO Schedule No": row.sro_schedule_no,
            "Item No": row.sro_item_serial_no,
        }
        lines.append(get_line(COLUMNS[ANNEX_L], company, values))
    return lines


# ============================================================
# SERVICES BY PROVINCE
# ============================================================


def is_service(row):
    """Of those that this return is about: the provinces tax the others."""
    return row.sales_tax_on != SERVICES and (
        get_scenario_id(row.sale_type) in SERVICE_SCENARIOS
        or cint(cstr(row.hs_code)[:2]) > LAST_CHAPTER_OF_GOODS
    )


def get_annex_p(company, from_date, to_date):
    """FBR shares out by this what is paid among the provinces."""
    values, taxes = defaultdict(float), defaultdict(float)
    for row in _get_sales(company, from_date, to_date):
        if not is_service(row) or (row.abroad and not row.sales_tax):
            continue
        area = AREAS.get(row.seller_province, AREAS["CAPITAL TERRITORY"])
        values[area] += row.value
        taxes[area] += get_federal_sales_tax(row)
    if not values:
        return []
    total = flt(sum(taxes.values()), 2)
    rows = [(str(number), area, values[area], taxes[area]) for number, area in enumerate(AREAS.values(), 1)]
    rows.append(("", "Total", sum(values.values()), total))
    names = [name for name, _fieldtype in COLUMNS[ANNEX_P]]
    return [
        get_line(
            COLUMNS[ANNEX_P],
            company,
            dict(
                zip(names, (*row, format_rate(flt(100 * row[-1] / total, 2)) if total else ""), strict=True)
            ),
        )
        for row in rows
    ]
