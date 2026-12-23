# Copyright (c) 2025, osama.ahmed@deliverydevs.com and contributors
# For license information, please see license.txt

import json

import frappe
from frappe import _
from frappe.utils import cint, flt, get_datetime, now_datetime, time_diff_in_hours

from fbr_e_invoicing.api.build_fbr_payload import get_note_type
from fbr_e_invoicing.api.fbr_advance import COVERED_STATUS
from fbr_e_invoicing.api.fbr_correction import get_correction_allowance

NOT_POSTED = "Not Posted"
NOT_REPORTED = "Return, Not Sent"
NO_ADVANCE_INVOICE = "Advance, No Invoice"
# Rule 150XC: invoices issued offline are uploaded within 24 hours of restoration.
UPLOAD_LIMIT_HOURS = 24


def execute(filters=None):
    filters = frappe._dict(filters or {})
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
        {"label": _("FBR Status"), "fieldname": "fbr_status", "fieldtype": "Data", "width": 110},
        {
            "label": _("FBR Invoice Number"),
            "fieldname": "custom_fbr_invoice_number",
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
    for doctype in ("Sales Invoice", "POS Invoice"):
        conditions = {
            "company": filters.company,
            "docstatus": 1,
            "posting_date": ["between", [filters.from_date, filters.to_date]],
            "custom_submit_to_fbr": 1,
        }
        if doctype == "Sales Invoice":
            # Their POS Invoices are reported individually.
            conditions["is_consolidated"] = 0
        if not frappe.has_permission(doctype, "read"):
            continue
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
                "custom_fbr_response",
            ],
            limit_page_length=0,
        ):
            row.doctype = doctype
            row.fbr_status = row.pop("custom_fbr_status") or NOT_POSTED
            if not row.custom_fbr_invoice_number:
                if cint(row.is_return) and not get_note_type(row):
                    row.fbr_status = NOT_REPORTED
                elif row.fbr_status != COVERED_STATUS:
                    issued_on = get_datetime(f"{row.posting_date} {row.posting_time or '0:00:00'}")
                    row.hours_waiting = flt(time_diff_in_hours(now_datetime(), issued_on), 1)
            row.message = _get_error(row.pop("custom_fbr_response"))
            rows.append(row)

    rows.extend(_get_advances_without_invoice(filters))
    if filters.fbr_status:
        rows = [row for row in rows if row.fbr_status == filters.fbr_status]
    return sorted(rows, key=lambda row: (row.posting_date, row.name), reverse=True)


def _get_advances_without_invoice(filters):
    """Payments on Sales Orders that no advance receipt invoice has taken up yet."""
    if not frappe.has_permission("Payment Entry", "read"):
        return []
    payments = {
        row.name: row
        for row in frappe.get_list(
            "Payment Entry",
            filters={
                "company": filters.company,
                "docstatus": 1,
                "payment_type": "Receive",
                "party_type": "Customer",
                "posting_date": ["between", [filters.from_date, filters.to_date]],
            },
            fields=["name", "company", "posting_date", "party", "source_exchange_rate"],
            limit_page_length=0,
        )
    }
    amounts = {}
    for row in frappe.get_all(
        "Payment Entry Reference",
        filters={
            "parent": ["in", list(payments) or [""]],
            "reference_doctype": "Sales Order",
            "allocated_amount": [">", 0],
        },
        fields=["parent", "allocated_amount"],
    ):
        amounts[row.parent] = amounts.get(row.parent, 0) + flt(row.allocated_amount)
    return [
        frappe._dict(
            doctype="Payment Entry",
            name=name,
            company=payments[name].company,
            posting_date=payments[name].posting_date,
            customer=payments[name].party,
            base_grand_total=flt(amount * (flt(payments[name].source_exchange_rate) or 1), 2),
            fbr_status=NO_ADVANCE_INVOICE,
            hours_waiting=flt(
                time_diff_in_hours(now_datetime(), get_datetime(payments[name].posting_date)), 1
            ),
            message=_("Use Create > Advance Receipt Invoice on the payment."),
        )
        for name, amount in amounts.items()
    ]


def _get_error(response):
    try:
        validation = json.loads(response or "{}").get("validationResponse") or {}
    except (ValueError, AttributeError):
        return ""
    errors = [validation.get("error")]
    for item in validation.get("invoiceStatuses") or []:
        if isinstance(item, dict) and item.get("error"):
            errors.append(_("Row {0}: {1}").format(item.get("itemSNo"), item["error"]))
    return "; ".join(str(error) for error in errors if error)


def get_summary(data, filters):
    counts = {}
    for row in data:
        counts[row.fbr_status] = counts.get(row.fbr_status, 0) + 1
    colors = {"Valid": "Green", "Invalid": "Red", "Error": "Orange"}
    overdue = sum(flt(row.get("hours_waiting")) > UPLOAD_LIMIT_HOURS for row in data)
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
