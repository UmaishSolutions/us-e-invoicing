"""Invoices that FBR rejected because of the HS Code or Sale Type of an item.

Neither of them touches the accounts, so they can be corrected on a submitted invoice until
FBR has it. That matters most at the till: once a shift is closed, its POS Invoices can no
longer be cancelled and amended.
"""

import frappe
from frappe import _
from frappe.utils import cstr

from fbr_e_invoicing.api.build_fbr_payload import RATE_FIELDS
from fbr_e_invoicing.api.fbr_errors import as_text, get_messages
from fbr_e_invoicing.api.fbr_queue import check_not_at_fbr, post_many
from fbr_e_invoicing.api.fbr_status import INVALID, SUPPORTED_DOCTYPES, is_reported

ROW_FIELDS = ("custom_hs_code", "custom_sale_type")
REPORTED_FIELDS = (*ROW_FIELDS, *RATE_FIELDS)
# More than this in one go would take longer than a user waits.
MAX_AT_ONCE = 100


def protect_reported_rows(doc, method=None):
    """`before_update_after_submit`: the rows stay as they were reported."""
    before = doc.get_doc_before_save()
    if not before or _get_row_data(before) == _get_row_data(doc):
        return
    if is_reported(doc):
        frappe.throw(
            _("FBR already has this invoice, so its HS Codes, Sale Types, rates and SROs cannot be changed.")
        )
    check_not_at_fbr(doc)


def _get_row_data(doc):
    return {row.name: [cstr(row.get(fieldname)) for fieldname in REPORTED_FIELDS] for row in doc.items}


@frappe.whitelist()
def get_rejected_invoices(item_code: str):
    """Rejected invoices that have another HS Code or Sale Type for this item than the item now.

    Only those that the user may send again. Returns the oldest `invoices` and the `total`.
    """
    frappe.has_permission("Item", "read", doc=item_code, throw=True)
    values = _get_item_values(item_code)
    invoices = []
    for doctype in SUPPORTED_DOCTYPES:
        if not frappe.has_permission(doctype, "submit"):
            continue
        rejected = frappe.get_list(
            doctype,
            filters={"docstatus": 1, "custom_fbr_status": INVALID, "custom_submit_to_fbr": 1},
            fields=["name", "customer_name", "posting_date", "custom_fbr_response"],
        )
        outdated = {
            row.parent
            for row in _get_rows(doctype, [row.name for row in rejected], item_code)
            if any(row[fieldname] != values[fieldname] for fieldname in ROW_FIELDS)
        }
        for row in rejected:
            if row.name in outdated:
                message = as_text(get_messages(cstr(row.pop("custom_fbr_response"))))
                invoices.append(row.update(doctype=doctype, message=message))
    invoices.sort(key=lambda row: (row.posting_date, row.name))
    return {"invoices": invoices[:MAX_AT_ONCE], "total": len(invoices)}


def _get_item_values(item_code):
    values = frappe.db.get_value("Item", item_code, ROW_FIELDS, as_dict=True)
    if not all(values.values()):
        frappe.throw(_("Enter the HS Code and the Sale Type of the item first."))
    return values


def _get_rows(doctype, invoices, item_code):
    if not invoices:
        return []
    filters, or_filters = {"parent": ["in", invoices]}, {"item_code": item_code}
    if doctype == "Sales Invoice":
        # Advance receipt invoices bill a sum. This is the item it was paid for.
        or_filters["custom_fbr_advance_item"] = item_code
    return frappe.get_all(
        f"{doctype} Item", filters=filters, or_filters=or_filters, fields=["parent", *ROW_FIELDS]
    )


@frappe.whitelist(methods=["POST"])
def correct_rejected_invoices(item_code: str):
    """Give them the HS Code and Sale Type of the item, and send them again.

    Returns the same as `post_invoices_to_fbr`.
    """
    invoices = get_rejected_invoices(item_code)["invoices"]
    values = _get_item_values(item_code)

    def correct(doc):
        for row in doc.items:
            if item_code in (row.item_code, row.get("custom_fbr_advance_item")):
                row.update(values)
        doc.save()

    return post_many([(row.doctype, row.name) for row in invoices], prepare=correct)
