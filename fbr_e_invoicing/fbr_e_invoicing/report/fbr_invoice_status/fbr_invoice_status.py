# Copyright (c) 2027, Umaish Solutions and contributors
# For license information, please see license.txt

"""Where every invoice of a period stands with FBR, and how long it has been waiting."""

import frappe
from frappe import _
from frappe.utils import cint, cstr, flt, get_datetime, now_datetime, time_diff_in_hours

from fbr_e_invoicing.api.fbr_advance import get_advances_without_invoice
from fbr_e_invoicing.api.fbr_correction import get_correction_allowance
from fbr_e_invoicing.api.fbr_errors import as_text, get_messages
from fbr_e_invoicing.api.fbr_status import (
    ERROR,
    INVALID,
    NOTHING_TO_REPORT,
    RETURN_NOT_SENT,
    SUPPORTED_DOCTYPES,
    VALID,
    get_fbr_status,
    get_invoice_number,
)

NO_ADVANCE_INVOICE = "Advance, No Invoice"
# Rule 150XC: invoices issued offline are uploaded within 24 hours of restoration.
UPLOAD_LIMIT_HOURS = 24


def execute(filters=None):
    filters = frappe._dict(filters or {})
    if not (filters.company and filters.from_date and filters.to_date):
        return get_columns(), []
    frappe.has_permission("Company", "read", doc=filters.company, throw=True)
    data = get_data(filters)
    return get_columns(), data, None, None, get_summary(data, filters)


def get_columns():
    return [
        {"label": _("Type"), "fieldname": "doctype", "fieldtype": "Data", "width": 110},
        {
            "label": _("Invoice"),
            "fieldname": "name",
            "fieldtype": "Dynamic Link",
            "options": "doctype",
            "width": 180,
        },
        {"label": _("Date"), "fieldname": "posting_date", "fieldtype": "Date", "width": 100},
        {
            "label": _("Customer"),
            "fieldname": "customer",
            "fieldtype": "Link",
            "options": "Customer",
            "width": 180,
        },
        {
            "label": _("Grand Total"),
            "fieldname": "base_grand_total",
            "fieldtype": "Currency",
            "options": "Company:company:default_currency",
            "width": 120,
        },
        {"label": _("FBR Status"), "fieldname": "fbr_status", "fieldtype": "Data", "width": 120},
        {
            "label": _("FBR Invoice Number"),
            "fieldname": "fbr_invoice_number",
            "fieldtype": "Data",
            "width": 220,
        },
        {
            "label": _("Hours Waiting"),
            "fieldname": "hours_waiting",
            "fieldtype": "Float",
            "precision": 1,
            "width": 110,
        },
        {"label": _("Message"), "fieldname": "message", "fieldtype": "Data", "width": 350},
    ]


def get_data(filters):
    rows = []
    for doctype in SUPPORTED_DOCTYPES:
        if frappe.has_permission(doctype, "read"):
            rows.extend(_get_invoices(doctype, filters))
    rows.extend(_get_advances(filters))
    if filters.fbr_status:
        rows = [row for row in rows if row.fbr_status == filters.fbr_status]
    return sorted(rows, key=lambda row: (row.posting_date, row.name), reverse=True)


def _get_invoices(doctype, filters):
    conditions = {
        "company": filters.company,
        "docstatus": 1,
        "is_opening": ["!=", "Yes"],
        "posting_date": ["between", [filters.from_date, filters.to_date]],
        "custom_submit_to_fbr": 1,
    }
    if doctype == "Sales Invoice":
        # Their POS Invoices are reported individually.
        conditions["is_consolidated"] = 0
    errors = dict(
        frappe.get_all(
            "FBR Queue",
            filters={"company": filters.company, "document_type": doctype},
            fields=["document_name", "error_message"],
            as_list=True,
        )
    )
    for row in frappe.get_list(
        doctype,
        filters=conditions,
        fields=[
            "name",
            "company",
            "posting_date",
            "posting_time",
            "is_return",
            "customer",
            "base_grand_total",
            "custom_fbr_status",
            "custom_fbr_invoice_number",
            "custom_fbr_sandbox",
            "custom_fbr_response",
        ],
    ):
        status, number = get_fbr_status(row), get_invoice_number(row)
        waits = not number and status not in (RETURN_NOT_SENT, *NOTHING_TO_REPORT)
        issued_on = get_datetime(f"{row.posting_date} {row.posting_time or '0:00:00'}")
        yield frappe._dict(
            doctype=doctype,
            name=row.name,
            company=row.company,
            posting_date=row.posting_date,
            customer=row.customer,
            base_grand_total=row.base_grand_total,
            fbr_status=status,
            fbr_invoice_number=number,
            hours_waiting=flt(time_diff_in_hours(now_datetime(), issued_on), 1) if waits else None,
            message=(
                errors.get(row.name)
                or (as_text(get_messages(cstr(row.custom_fbr_response))) if row.custom_fbr_response else "")
            )
            if waits
            else "",
        )


def _get_advances(filters):
    for row in get_advances_without_invoice(filters.company, filters.from_date, filters.to_date):
        yield frappe._dict(
            doctype="Payment Entry",
            name=row.name,
            company=row.company,
            posting_date=row.posting_date,
            customer=row.party,
            base_grand_total=row.amount,
            fbr_status=NO_ADVANCE_INVOICE,
            hours_waiting=flt(time_diff_in_hours(now_datetime(), get_datetime(row.posting_date)), 1),
            message=_("Use Create > Advance Receipt Invoice on the payment."),
        )


def get_summary(data, filters):
    counts = {}
    for row in data:
        counts[row.fbr_status] = counts.get(row.fbr_status, 0) + 1
    colors = {VALID: "Green", INVALID: "Red", ERROR: "Orange"}
    overdue = sum(cint(flt(row.get("hours_waiting")) > UPLOAD_LIMIT_HOURS) for row in data)
    allowance = get_correction_allowance(filters.company)
    return [
        {
            "label": _(status),
            "value": count,
            "datatype": "Int",
            "indicator": colors.get(status, "Grey"),
        }
        for status, count in counts.items()
    ] + [
        {
            "label": _("Waiting over {0} Hours").format(UPLOAD_LIMIT_HOURS),
            "value": overdue,
            "datatype": "Int",
            "indicator": "Red" if overdue else "Green",
        },
        {
            "label": _("Left to Correct at FBR This Month (Estimate)"),
            "value": allowance.left,
            "datatype": "Currency",
            "currency": allowance.currency,
            "indicator": "Green" if allowance.left else "Red",
        },
    ]
