# Copyright (c) 2027, Umaish Solutions and contributors
# For license information, please see license.txt

"""The purchases of a period with the input tax on them, and what could keep FBR from accepting it.

Amounts are in company currency. Returns are negative.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt

from fbr_e_invoicing.api.fbr_purchase import get_purchases
from fbr_e_invoicing.utils import get_report_column


def execute(filters=None):
    filters = frappe._dict(filters or {})
    if not (filters.company and filters.from_date and filters.to_date):
        return get_columns(), []
    frappe.has_permission("Company", "read", doc=filters.company, throw=True)
    rows = get_purchases(filters.company, filters.from_date, filters.to_date, filters.supplier)
    summary = get_summary(rows)
    if cint(filters.only_to_check):
        rows = [row for row in rows if row.problems]
    if cint(filters.only_withheld):
        rows = [row for row in rows if row.sales_tax_withheld or row.service_tax_withheld]
    for row in rows:
        row.what_to_check = " ".join(row.problems)
    return get_columns(), rows, None, None, summary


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
        # Provincial: it is claimed from the province, if at all.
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
    withheld = [
        {
            "label": label,
            "value": value,
            "datatype": "Currency",
            "currency": currency,
        }
        for label, value in (
            (_("Withheld for FBR"), flt(sum(row.sales_tax_withheld for row in rows), 2)),
            (_("Withheld for a Province"), flt(sum(row.service_tax_withheld for row in rows), 2)),
        )
        if value
    ]
    return [
        {
            "label": _("Input Tax"),
            "value": flt(sum(row.input_tax for row in rows), 2),
            "datatype": "Currency",
            "currency": currency,
        },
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
        *withheld,
    ]
