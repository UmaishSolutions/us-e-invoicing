# Copyright (c) 2027, Umaish Solutions and contributors
# For license information, please see license.txt

"""Goods that went from one address to another: what the Stock Transfer Notes say, what the books say, and
what the warehouse has acknowledged."""

import frappe
from frappe import _
from frappe.utils import cint, date_diff, flt, get_datetime, nowdate

from fbr_e_invoicing.api.fbr_stock_transfer import IN_TRANSIT, NO_NOTE, NOTE, get_register
from fbr_e_invoicing.utils import get_report_column

# Longer than any lorry needs inside the country.
MAX_DAYS_ON_THE_ROAD = 7


def execute(filters=None):
    filters = frappe._dict(filters or {})
    if not (filters.company and filters.from_date and filters.to_date):
        return get_columns(), []
    for doctype, name in ((NOTE, None), ("Company", filters.company)):
        frappe.has_permission(doctype, "read", name, throw=True)
    rows, unknown = get_register(filters.company, filters.from_date, filters.to_date)
    if filters.warehouse:
        rows = [row for row in rows if filters.warehouse in (row.from_warehouse, row.to_warehouse)]
    for row in rows:
        row.what_to_do = get_advice(row)
    summary = get_summary(rows)
    if cint(filters.only_to_check):
        rows = [row for row in rows if row.what_to_do]
    message = unknown and _(
        "These warehouses have no address, so nobody can tell whether goods leave the premises when they go "
        "there: {0}. Enter it on the Warehouse or on the group it is in."
    ).format(", ".join(frappe.utils.get_link_to_form("Warehouse", name) for name in unknown))
    return get_columns(), rows, message or None, None, summary


def get_advice(row):
    if row.status == NO_NOTE:
        return _("The goods went without a Stock Transfer Note.")
    advice = []
    if not row.is_booked:
        advice.append(
            _("Submit the Stock Entry.")
            if row.stock_entry
            else _("Move the goods in ERPNext: no Stock Entry.")
        )
    if row.difference:
        text = (
            _("Find out why {0} {1} are missing.")
            if row.difference < 0
            else _("{0} {1} more have arrived than were dispatched.")
        )
        quantity = flt(abs(row.difference), 3)
        # 1 and not 1.0
        advice.append(text.format(cint(quantity) if quantity == cint(quantity) else quantity, row.uom))
    elif (
        row.status == IN_TRANSIT
        and date_diff(nowdate(), get_datetime(row.dispatched_on)) > MAX_DAYS_ON_THE_ROAD
    ):
        advice.append(_("Ask the warehouse to acknowledge the receipt."))
    return " ".join(advice)


def get_columns():
    return [
        get_report_column(_("Dispatched On"), "dispatched_on", 185, fieldtype="Datetime"),
        get_report_column(_("Stock Transfer Note"), "note", 175, fieldtype="Link", options=NOTE),
        get_report_column(_("Status"), "status", 190),
        get_report_column(_("What to Do"), "what_to_do", 300),
        get_report_column(
            _("Despatching Unit"), "from_warehouse", 170, fieldtype="Link", options="Warehouse"
        ),
        get_report_column(
            _("Receiving Warehouse"), "to_warehouse", 170, fieldtype="Link", options="Warehouse"
        ),
        get_report_column(_("Item"), "item_code", 150, fieldtype="Link", options="Item"),
        get_report_column(_("Description of Goods"), "description", 200),
        get_report_column(_("Dispatched"), "qty", 110, fieldtype="Float"),
        get_report_column(_("Received"), "received_qty", 110, fieldtype="Float"),
        get_report_column(_("Difference"), "difference", 110, fieldtype="Float"),
        get_report_column(_("UOM"), "uom", 80),
        get_report_column(_("Value at Cost"), "amount", 130, fieldtype="Currency"),
        get_report_column(_("Vehicle Registration No"), "vehicle_no", 150),
        get_report_column(_("Stock Entry"), "stock_entry", 170, fieldtype="Link", options="Stock Entry"),
        get_report_column(_("Received On"), "received_on", 185, fieldtype="Datetime"),
    ]


def get_summary(rows):
    def count(label, names, color):
        names = set(names)
        return {
            "label": label,
            "value": len(names),
            "datatype": "Int",
            "indicator": color if names else "Green",
        }

    return [
        {
            "label": _("Stock Transfer Notes"),
            "value": len({row.note for row in rows if row.note}),
            "datatype": "Int",
        },
        count(
            _("Transfers Without a Note"), (row.stock_entry for row in rows if row.status == NO_NOTE), "Red"
        ),
        count(_("Not Acknowledged Yet"), (row.note for row in rows if row.status == IN_TRANSIT), "Orange"),
        count(_("Received with Difference"), (row.note for row in rows if row.difference), "Red"),
    ]
