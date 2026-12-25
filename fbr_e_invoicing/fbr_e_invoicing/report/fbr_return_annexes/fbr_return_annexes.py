# Copyright (c) 2027, Umaish Solutions and contributors
# For license information, please see license.txt

"""The annexes of the monthly sales tax return, each with the columns that FBR's form has.

Rule 18(1) of the Sales Tax Rules: a return is invalid if an annex that applies is not filled in.
"""

import frappe
from frappe import _
from frappe.utils import flt

from fbr_e_invoicing.api import fbr_annex, fbr_more_annexes, fbr_stock_annexes
from fbr_e_invoicing.api.fbr_annex import ANNEX_A, ANNEX_C, get_annex_a, get_annex_c, get_annex_columns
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
from fbr_e_invoicing.api.fbr_stock_annexes import (
    ANNEX_H1,
    ANNEX_J,
    get_annex_h1,
    get_annex_j,
    get_other_columns,
)
from fbr_e_invoicing.fbr_e_invoicing.report.fbr_input_tax_report.fbr_input_tax_report import (
    claims_service_tax,
)
from fbr_e_invoicing.fbr_e_invoicing.report.fbr_sales_tax_report.fbr_sales_tax_report import get_data

COLUMNS = {**fbr_annex.COLUMNS, **fbr_more_annexes.COLUMNS, **fbr_stock_annexes.COLUMNS}
ABOUT_STOCK = (ANNEX_H1, ANNEX_J)


def execute(filters=None):
    filters = frappe._dict(filters or {})
    if filters.annex not in COLUMNS:
        filters.annex = ANNEX_A
    columns = get_columns(filters.annex)
    if not (filters.company and filters.from_date and filters.to_date):
        return columns, []
    frappe.has_permission("Company", "read", doc=filters.company, throw=True)
    rows = GET_ROWS[filters.annex](filters.company, filters.from_date, filters.to_date)
    return columns, rows, get_message(filters.annex, rows)


def get_columns(annex):
    columns = get_annex_columns(COLUMNS[annex])
    if annex not in ABOUT_STOCK:
        return columns
    # These have no number: they are not on FBR's form.
    first = len(columns)
    for column, (label, _fieldtype) in zip(
        get_annex_columns((*COLUMNS[annex], *get_other_columns()))[first:], get_other_columns(), strict=True
    ):
        columns.append({**column, "label": label})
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
    ANNEX_H1: get_annex_h1,
    ANNEX_I: get_annex_i,
    ANNEX_J: get_annex_j,
}


def get_message(annex, rows):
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
        ANNEX_H1: [
            _("Goods that were bought and sold. Importers, distributors and wholesalers need this annex."),
            about_costs,
        ],
        ANNEX_I: [_("Debit and credit notes. Submit this annex and Annex-C by the 10th of the next month.")],
        ANNEX_J: [_("Goods that were made and sold. Manufacturers need this annex."), about_costs],
    }[annex]
    if annex in ABOUT_STOCK and _has_other_movements(annex, rows):
        messages.append(
            _(
                "Look at the last two columns: the stock has changed in other ways too, for example by a "
                "Stock Reconciliation. FBR's closing balance does not have that."
            )
        )
    return " ".join(messages)


def _has_other_movements(annex, rows):
    first = len(COLUMNS[annex]) + 1
    return any(flt(row[f"column_{number}"]) for row in rows for number in (first, first + 1))
