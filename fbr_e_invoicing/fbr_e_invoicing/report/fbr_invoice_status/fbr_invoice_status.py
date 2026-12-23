# Copyright (c) 2025, osama.ahmed@deliverydevs.com and contributors
# For license information, please see license.txt

import json

import frappe
from frappe import _

NOT_POSTED = "Not Posted"


def execute(filters=None):
    filters = frappe._dict(filters or {})
    data = get_data(filters)
    return get_columns(), data, None, None, get_summary(data)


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
            row.message = _get_error(row.pop("custom_fbr_response"))
            rows.append(row)

    if filters.fbr_status:
        rows = [row for row in rows if row.fbr_status == filters.fbr_status]
    return sorted(rows, key=lambda row: (row.posting_date, row.name), reverse=True)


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


def get_summary(data):
    counts = {}
    for row in data:
        counts[row.fbr_status] = counts.get(row.fbr_status, 0) + 1
    colors = {"Valid": "Green", "Invalid": "Red", "Error": "Orange"}
    return [
        {
            "label": _(status),
            "value": count,
            "datatype": "Int",
            "indicator": colors.get(status, "Grey"),
        }
        for status, count in counts.items()
    ]
