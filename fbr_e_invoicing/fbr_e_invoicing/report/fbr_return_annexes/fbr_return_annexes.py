# Copyright (c) 2027, Umaish Solutions and contributors
# For license information, please see license.txt

"""The annexes of the monthly sales tax return, each with the columns that FBR's form has.

Rule 18(1) of the Sales Tax Rules: a return is invalid if an annex that applies is not filled in.
"""

import frappe
from frappe import _
from frappe.utils import flt, formatdate, get_first_day, get_link_to_form

from fbr_e_invoicing.api import (
    fbr_annex,
    fbr_duty_annexes,
    fbr_more_annexes,
    fbr_steel_statement,
    fbr_stock_annexes,
    fbr_stock_statement,
)
from fbr_e_invoicing.api.fbr_annex import ANNEX_A, ANNEX_C, get_annex_a, get_annex_c, get_annex_columns
from fbr_e_invoicing.api.fbr_duty_annexes import (
    ANNEX_E,
    ANNEX_E1,
    ANNEX_G,
    ANNEX_L,
    ANNEX_P,
    get_annex_e,
    get_annex_e1,
    get_annex_g,
    get_annex_l,
    get_annex_p,
)
from fbr_e_invoicing.api.fbr_more_annexes import (
    ANNEX_B,
    ANNEX_C1,
    ANNEX_D,
    ANNEX_I,
    get_annex_b,
    get_annex_c1,
    get_annex_d,
    get_annex_i,
)
from fbr_e_invoicing.api.fbr_purchase import get_purchases
from fbr_e_invoicing.api.fbr_steel_statement import (
    ANNEX_K,
    ANNEX_K_B,
    ANNEX_K_SHIPS,
    get_annex_k,
    get_annex_k_b,
    get_annex_k_ships,
)
from fbr_e_invoicing.api.fbr_stock_annexes import (
    ANNEX_H1,
    ANNEX_J,
    get_annex_h1,
    get_annex_j,
    get_other_columns,
)
from fbr_e_invoicing.api.fbr_stock_statement import (
    ANNEX_F,
    ANNEX_H,
    get_annex_f,
    get_annex_h,
    get_more_columns,
)
from fbr_e_invoicing.fbr_e_invoicing.report.fbr_input_tax_report.fbr_input_tax_report import (
    claims_service_tax,
)
from fbr_e_invoicing.fbr_e_invoicing.report.fbr_sales_tax_report.fbr_sales_tax_report import get_data

COLUMNS = {
    **fbr_annex.COLUMNS,
    **fbr_more_annexes.COLUMNS,
    **fbr_duty_annexes.COLUMNS,
    **fbr_stock_annexes.COLUMNS,
    **fbr_stock_statement.COLUMNS,
    **fbr_steel_statement.COLUMNS,
}
# Columns that FBR's form does not have. They have no number.
MORE_COLUMNS = {ANNEX_H1: get_other_columns, ANNEX_J: get_other_columns, ANNEX_H: get_more_columns}
# These have their own totals, or lines that nobody can add up.
WITHOUT_TOTAL = (ANNEX_E, ANNEX_F, ANNEX_K, ANNEX_K_B, ANNEX_K_SHIPS, ANNEX_P)
STATEMENTS = {
    **dict.fromkeys((ANNEX_F, ANNEX_H), fbr_stock_statement.STATEMENT),
    **dict.fromkeys((ANNEX_K, ANNEX_K_B, ANNEX_K_SHIPS), fbr_steel_statement.STATEMENT),
}


def execute(filters=None):
    filters = frappe._dict(filters or {})
    if filters.annex not in COLUMNS:
        filters.annex = ANNEX_A
    if not (filters.company and filters.from_date and filters.to_date):
        return get_columns(filters.annex), []
    frappe.has_permission("Company", "read", doc=filters.company, throw=True)
    rows = GET_ROWS[filters.annex](filters.company, filters.from_date, filters.to_date)
    message = get_message(filters.annex, rows, filters.company, filters.to_date)
    # What stands between them is the chart and the numbers above it.
    return get_columns(filters.annex, rows), rows, message, None, None, filters.annex in WITHOUT_TOTAL


def get_columns(annex, rows=()):
    more = MORE_COLUMNS[annex]() if annex in MORE_COLUMNS else ()
    columns = get_annex_columns((*COLUMNS[annex], *more), rows)
    for column, (label, _fieldtype) in zip(columns[len(COLUMNS[annex]) :], more, strict=True):
        column["label"] = label
    return columns


def _get_purchases(company, from_date, to_date):
    purchases = get_purchases(company, from_date, to_date)
    return get_annex_a(company, purchases, claims_service_tax(company, to_date))


def _get_sales(company, from_date, to_date):
    filters = frappe._dict(company=company, from_date=from_date, to_date=to_date)
    return get_annex_c(company, get_data(filters))


GET_ROWS = {
    ANNEX_A: _get_purchases,
    ANNEX_B: get_annex_b,
    ANNEX_C: _get_sales,
    ANNEX_C1: get_annex_c1,
    ANNEX_D: get_annex_d,
    ANNEX_E: get_annex_e,
    ANNEX_E1: get_annex_e1,
    ANNEX_F: get_annex_f,
    ANNEX_G: get_annex_g,
    ANNEX_H: get_annex_h,
    ANNEX_H1: get_annex_h1,
    ANNEX_I: get_annex_i,
    ANNEX_J: get_annex_j,
    ANNEX_K: get_annex_k,
    ANNEX_K_B: get_annex_k_b,
    ANNEX_K_SHIPS: get_annex_k_ships,
    ANNEX_L: get_annex_l,
    ANNEX_P: get_annex_p,
}


def get_message(annex, rows, company, to_date):
    """What the annex is, who needs it, and what to look at."""
    about_costs = _("All values are what the goods have cost.")
    messages = {
        ANNEX_A: [_("Purchases in Pakistan.")],
        ANNEX_B: [_("Imports, from the FBR Goods Declarations of the period.")],
        ANNEX_C: [_("Sales in Pakistan. Submit this annex and Annex-I by the 10th of the next month.")],
        ANNEX_C1: [_("What customers in Pakistan have paid for their invoices.")],
        ANNEX_D: [
            _("Exports, from the FBR Goods Declarations of the period."),
            _("Enter yourself which part of the value is admissible for a refund."),
        ],
        ANNEX_E: [
            _("Federal excise duty, except what is collected like sales tax."),
            _("The arrears and the duty on inputs come from the FBR Sales Tax Return."),
        ],
        ANNEX_E1: [
            _("Federal excise duty on natural gas."),
            _("Enter yourself where the well is."),
        ],
        ANNEX_F: [_("Value, sales tax and value addition tax that are carried forward.")],
        ANNEX_G: [_("Arrears of sales tax, as they are entered on the FBR Sales Tax Return.")],
        ANNEX_H: [_("What was bought, and what it was used for. FBR pays no refund without this annex.")],
        ANNEX_H1: [
            _("Goods that were bought and sold. Importers, distributors and wholesalers need this annex."),
            about_costs,
        ],
        ANNEX_I: [_("Debit and credit notes. Submit this annex and Annex-C by the 10th of the next month.")],
        ANNEX_J: [_("Goods that were made and sold. Manufacturers need this annex."), about_costs],
        ANNEX_K: [_("Electricity and supplies of steel makers.")],
        ANNEX_K_B: [_("Supplies of ship breakers.")],
        ANNEX_K_SHIPS: [_("The ships that are being broken: rows Q to V of the form.")],
        ANNEX_L: [_("Petroleum levy and climate support levy on petroleum products.")],
        ANNEX_P: [
            _("Services with federal sales tax. FBR divides the tax among the provinces by this annex."),
        ],
    }[annex]
    if annex in STATEMENTS:
        messages.append(_get_source(STATEMENTS[annex], company, to_date))
    if annex in (ANNEX_H1, ANNEX_J) and _has_other_movements(annex, rows):
        messages.append(
            _(
                "Look at the last two columns: the stock has changed in other ways too, for example by a "
                "Stock Reconciliation. FBR's closing balance does not have that."
            )
        )
    return " ".join(messages)


def _get_source(doctype, company, to_date):
    """These annexes are about one month, that in which the period ends."""
    filters = {"company": company, "from_date": get_first_day(to_date), "docstatus": ["<", 2]}
    name, docstatus = frappe.db.get_value(doctype, filters, ["name", "docstatus"]) or (None, None)
    if not name:
        return _("There is no {0} for {1} yet: create one.").format(
            _(doctype), formatdate(to_date, "MMMM yyyy")
        )
    text = _("The figures come from {0}.") if docstatus else _("The figures come from {0}, a draft.")
    return text.format(get_link_to_form(doctype, name))


def _has_other_movements(annex, rows):
    first = len(COLUMNS[annex]) + 1
    return any(flt(row[f"column_{number}"]) for row in rows for number in (first, first + 1))
