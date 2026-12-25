# Copyright (c) 2027, Umaish Solutions and contributors
# For license information, please see license.txt

"""The purchases of a period with the input tax on them, and what could keep FBR from accepting it.

Amounts are in company currency. Returns are negative.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt

from fbr_e_invoicing.api.fbr_annex import ANNEX_A, COLUMNS, get_annex_a, get_annex_columns
from fbr_e_invoicing.api.fbr_dashboard import RETURN
from fbr_e_invoicing.api.fbr_purchase import get_purchases
from fbr_e_invoicing.utils import get_report_column


def execute(filters=None):
    filters = frappe._dict(filters or {})
    is_annex = filters.layout == ANNEX_A
    columns = get_annex_columns(COLUMNS[ANNEX_A]) if is_annex else get_columns()
    if not (filters.company and filters.from_date and filters.to_date):
        return columns, []
    frappe.has_permission("Company", "read", doc=filters.company, throw=True)
    rows = get_purchases(filters.company, filters.from_date, filters.to_date, filters.supplier)
    summary = get_summary(rows)
    if cint(filters.only_to_check):
        rows = [row for row in rows if row.problems]
    if cint(filters.only_withheld):
        rows = [row for row in rows if row.sales_tax_withheld or row.service_tax_withheld]
    if is_annex:
        rows = get_annex_a(filters.company, rows, claims_service_tax(filters.company, filters.to_date))
    else:
        for row in rows:
            row.what_to_check = " ".join(row.problems)
    return columns, rows, None, None, summary


def claims_service_tax(company, to_date):
    """As in the return of the month, or else in the last one."""
    returns = {"company": company, "docstatus": ["<", 2], "from_date": ["<=", to_date]}
    return cint(frappe.db.get_value(RETURN, returns, "claim_service_tax", order_by="from_date desc"))


def get_columns():
    def amount(label, fieldname, width=110):
        currency = "Company:company:default_currency"
        return get_report_column(label, fieldname, width, fieldtype="Currency", options=currency)

    return [
        get_report_column(_("Purchase Invoice"), "name", 200, fieldtype="Link", options="Purchase Invoice"),
        get_report_column(_("Date"), "posting_date", 110, fieldtype="Date"),
        get_report_column(_("Supplier"), "supplier", 170, fieldtype="Link", options="Supplier"),
        get_report_column(_("What to Check"), "what_to_check", 400),
        amount(_("Value Excl. Sales Tax"), "base_net_total", 170),
        amount(_("Sales Tax"), "sales_tax"),
        # Provincial. It is input tax at FBR too, section 2(14)(d) of the Sales Tax Act, except for the
        # services that FBR has excluded.
        amount(_("Sales Tax on Services"), "service_tax", 170),
        amount(_("Further Tax"), "further_tax"),
        amount(_("Extra Tax"), "extra_tax"),
        amount(_("FED"), "fed"),
        # What the supplier does not get. It is owed to FBR, or to a province.
        amount(_("Sales Tax Withheld"), "sales_tax_withheld", 150),
        amount(_("Sales Tax on Services Withheld"), "service_tax_withheld", 220),
        amount(_("Total"), "base_grand_total", 130),
        get_report_column(_("FBR Invoice Number"), "fbr_invoice_number", 230),
        get_report_column(_("Supplier Invoice No"), "bill_no", 160),
        get_report_column(_("Supplier Invoice Date"), "bill_date", 170, fieldtype="Date"),
        get_report_column(_("NTN / CNIC"), "tax_id", 130),
        get_report_column(_("Sales Tax Status"), "taxpayer_status", 140),
        get_report_column(_("Filer Status"), "filer_status", 140),
    ]


def get_summary(rows):
    to_check = [row for row in rows if row.problems]
    currency = frappe.get_cached_value("Company", rows[0].company, "default_currency") if rows else None

    def get_total(label, fieldname):
        value = flt(sum(row[fieldname] for row in rows), 2)
        return {"label": label, "value": value, "datatype": "Currency", "currency": currency}

    on_services = get_total(_("Sales Tax on Services"), "service_tax")
    withheld = [
        get_total(_("Withheld for FBR"), "sales_tax_withheld"),
        get_total(_("Withheld for a Province"), "service_tax_withheld"),
    ]
    return [
        get_total(_("Sales Tax"), "sales_tax"),
        *([on_services] if on_services["value"] else []),
        {
            "label": _("Input Tax to Check"),
            "value": flt(sum(row.input_tax for row in to_check), 2),
            "datatype": "Currency",
            "currency": currency,
            "indicator": "Red" if to_check else "Green",
        },
        {
            "label": _("Invoices to Check"),
            "value": len(to_check),
            "datatype": "Int",
            "indicator": "Red" if to_check else "Green",
        },
        *(card for card in withheld if card["value"]),
    ]
