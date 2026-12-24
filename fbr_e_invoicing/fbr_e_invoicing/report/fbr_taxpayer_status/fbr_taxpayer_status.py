# Copyright (c) 2027, Umaish Solutions and contributors
# For license information, please see license.txt

"""All customers or suppliers: their numbers, what FBR says about them, and what to do about it."""

import frappe
from frappe import _
from frappe.utils import cint

from fbr_e_invoicing.api.fbr_taxpayer import (
    ACTIVE,
    CHECKED_FIELD,
    CNIC_FIELDS,
    FILER_DATE_FIELD,
    FILER_FIELD,
    LIKELY_NON_FILER,
    NON_FILER,
    PARTY_FIELDS,
    REGISTRATION_FIELD,
    STATUS_FIELD,
    get_advice,
    get_numbers,
)
from fbr_e_invoicing.utils import get_report_column


def execute(filters=None):
    filters = frappe._dict(filters or {})
    doctype = filters.party_type or "Customer"
    if doctype not in PARTY_FIELDS:
        frappe.throw(_("Only Customers and Suppliers can be checked."))
    rows = get_rows(doctype)
    summary = get_summary(doctype, rows)
    columns = get_columns(doctype)
    if all(row.party_name == row.party for row in rows):
        columns = [column for column in columns if column["fieldname"] != "party_name"]
    if cint(filters.only_to_check):
        rows = [row for row in rows if row.what_to_do]
    return columns, rows, None, None, summary


def get_rows(doctype):
    """The user sees whom the user may read."""
    fields = [*PARTY_FIELDS[doctype], f"{doctype.lower()}_name as party_name"]
    rows = frappe.get_list(
        doctype, filters={"disabled": 0}, fields=fields, order_by="name", limit_page_length=0
    )
    for row in rows:
        row.update(
            party=row.name,
            ntn=row.tax_id or row.get("ntn"),
            cnic=row[CNIC_FIELDS[doctype]],
            stn=row.get("stn") or row.get("custom_stn"),
            sales_tax=row[STATUS_FIELD],
            asked_on=row[CHECKED_FIELD],
            filer=row[FILER_FIELD],
            filer_date=row[FILER_DATE_FIELD],
            registration=row.get(REGISTRATION_FIELD),
            what_to_do=" ".join(get_advice(doctype, row)),
        )
    return rows


def get_columns(doctype):
    columns = [
        get_report_column(_(doctype), "party", 190, fieldtype="Link", options=doctype),
        get_report_column(_("Name"), "party_name", 190),
        get_report_column(_("Sales Tax Status"), "sales_tax", 140),
        get_report_column(_("Filer Status"), "filer", 140),
        get_report_column(_("What to Do"), "what_to_do", 420),
        get_report_column(_("Tax ID or NTN"), "ntn", 140),
        get_report_column(_("CNIC"), "cnic", 150),
        get_report_column(_("STN"), "stn", 150),
        get_report_column(_("FBR Asked On"), "asked_on", 170, fieldtype="Datetime"),
        get_report_column(_("Filer Status Entered On"), "filer_date", 180, fieldtype="Date"),
    ]
    if doctype == "Customer":
        columns.insert(3, get_report_column(_("FBR Registration"), "registration", 140))
    return columns


def get_summary(doctype, rows):
    def count(label, found, color):
        return {
            "label": label,
            "value": len(found),
            "datatype": "Int",
            "indicator": color if found else "Green",
        }

    return [
        {
            "label": _("Customers") if doctype == "Customer" else _("Suppliers"),
            "value": len(rows),
            "datatype": "Int",
        },
        count(
            _("Not Active for Sales Tax"),
            [row for row in rows if row.sales_tax and row.sales_tax != ACTIVE],
            "Red",
        ),
        count(
            _("Non-Filers or Likely"),
            [row for row in rows if row.filer in (NON_FILER, LIKELY_NON_FILER)],
            "Red",
        ),
        count(
            _("Not Asked Yet"),
            [row for row in rows if not row.asked_on and get_numbers(doctype, row)],
            "Orange",
        ),
    ]
