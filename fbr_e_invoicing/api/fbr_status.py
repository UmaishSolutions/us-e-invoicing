"""Where an invoice stands with FBR."""

import re

import frappe
from frappe import _
from frappe.utils import cint, cstr

from fbr_e_invoicing.utils import get_configuration_error, is_fbr_enabled, is_production

VALID, INVALID, ERROR = "Valid", "Invalid", "Error"
# Shown for submitted invoices without a status of their own.
NOT_POSTED, RETURN_NOT_SENT, NOT_FOR_FBR = "Not Posted", "Return, Not Sent", "Not for FBR"
# FBR refuses invoices without a value, so these are never sent.
PAID_IN_ADVANCE, NO_VALUE = "Paid in Advance", "No Value"
NOTHING_TO_REPORT = (PAID_IN_ADVANCE, NO_VALUE)
SUPPORTED_DOCTYPES = ("Sales Invoice", "POS Invoice")
STATUS_FIELDS = ("company", "custom_fbr_invoice_number", "custom_fbr_status", "custom_fbr_sandbox")
# The seller's NTN (7) or CNIC (13), "DI" and the time in milliseconds: 22 or 28 characters.
FBR_NUMBER = re.compile(r"[0-9A-Z]{7}(\d{6})?DI\d{13}")
SHOWN_ATTEMPTS = 5


def get_sandbox_flag(company):
    """`custom_fbr_sandbox` of the invoices that count: real ones, or tests while testing."""
    return cint(not is_production(company))


def is_test_result(doc):
    """FBR's test system accepted this invoice, and the Company reports real ones by now."""
    return bool(cint(doc.get("custom_fbr_sandbox"))) and is_production(doc.get("company"))


def get_invoice_number(doc):
    """The FBR Invoice Number, unless it is only one of the test system."""
    return "" if is_test_result(doc) else cstr(doc.get("custom_fbr_invoice_number")).strip()


def is_reported(doc):
    """FBR has this invoice, so it must not be sent again."""
    if is_test_result(doc):
        return False
    return bool(get_invoice_number(doc)) or cstr(doc.get("custom_fbr_status")).casefold() == "valid"


def is_opening_invoice(doc):
    """It only brings a balance into ERPNext. The sale was invoiced elsewhere."""
    return doc.get("is_opening") == "Yes"


def is_till_sale(doc):
    """Made on the POS screen, which can also create Sales Invoices in place of POS Invoices."""
    return doc.doctype == "POS Invoice" or bool(cint(doc.get("is_created_using_pos")))


def get_fbr_status(row):
    """The status to show for a submitted invoice, or a row with these fields of one."""
    from fbr_e_invoicing.api.build_fbr_payload import get_note_type

    if not get_invoice_number(row):
        if row.get("custom_submit_to_fbr") == 0 or is_opening_invoice(row):
            return NOT_FOR_FBR
        if cint(row.get("is_return")) and not get_note_type(row):
            return RETURN_NOT_SENT
        if is_test_result(row):
            return NOT_POSTED
    return cstr(row.get("custom_fbr_status")) or NOT_POSTED


def get_invoice(doctype, name):
    """The few fields that say where an invoice stands, without loading all of it."""
    return frappe.db.get_value(doctype, name, ["name", "docstatus", *STATUS_FIELDS], as_dict=True)


def show_state(doc, method=None):
    """`onload` of Sales and POS Invoices: what the FBR tab shows."""
    if not is_fbr_enabled(doc.company):
        return
    try:
        doc.set_onload("fbr", get_state(doc) if doc.docstatus else get_draft_state(doc))
    except Exception:
        # Whatever is wrong with the FBR data, the invoice itself has to open.
        frappe.log_error(title=f"FBR: state of {doc.name}", message=frappe.get_traceback())


def get_draft_state(doc):
    """What FBR would reject, so that nobody has to submit an invoice to find out."""
    from fbr_e_invoicing.api.build_fbr_payload import get_not_reportable_reason
    from fbr_e_invoicing.api.fbr_submission import is_reported_automatically
    from fbr_e_invoicing.api.fbr_validation import (
        get_messages,
        is_fbr_applicable,
        is_further_tax_missing,
    )

    state = {
        "draft": True,
        "automatic": is_reported_automatically(doc),
        "production": is_production(doc.company),
        "reported": is_reported(doc),
        "wanted": bool(cint(doc.get("custom_submit_to_fbr"))),
        "not_reportable_reason": "",
        "errors": [],
        "warnings": [],
    }
    if state["reported"] or not state["wanted"]:
        return state
    if is_fbr_applicable(doc):
        state["errors"], state["warnings"] = get_messages(doc)
        state["further_tax_missing"] = not state["errors"] and is_further_tax_missing(doc)
    else:
        state["not_reportable_reason"] = get_not_reportable_reason(doc)
    return state


def get_state(doc):
    from fbr_e_invoicing.api.build_fbr_payload import get_not_reportable_reason
    from fbr_e_invoicing.api.fbr_errors import get_messages
    from fbr_e_invoicing.api.fbr_queue import UNCONFIRMED, get_pause

    queue = frappe.db.get_value(
        "FBR Queue",
        {"document_type": doc.doctype, "document_name": doc.name},
        ["name", "status", "retry_count", "next_retry_at", "failure_type", "error_message"],
        as_dict=True,
    )
    reported = is_reported(doc)
    wanted = bool(cint(doc.get("custom_submit_to_fbr")))
    reason = "" if reported or not wanted else get_not_reportable_reason(doc)
    state = {
        "reported": reported,
        "test_result": is_test_result(doc),
        "production": is_production(doc.company),
        "wanted": wanted,
        "not_reportable_reason": reason,
        "messages": [] if reported else get_messages(cstr(doc.get("custom_fbr_response"))),
        "queue": queue,
        "unconfirmed": bool(queue and queue.failure_type == UNCONFIRMED),
        "attempts": _get_attempts(doc),
        "can_post": bool(
            doc.docstatus == 1
            and wanted
            and not reported
            and not reason
            and not (queue and queue.status == "Processing")
        ),
    }
    if queue and queue.status == "Pending":
        state["waiting_for"] = get_configuration_error(doc.company) or get_pause(doc.company)
    return state


def _get_attempts(doc):
    """The last attempts, for those who may open FBR Logs."""
    if not frappe.has_permission("FBR Logs", "read"):
        return []
    return frappe.get_all(
        "FBR Logs",
        filters={"document_type": doc.doctype, "document_name": doc.name},
        fields=["name", "status", "submitted_at", "validation_errors", "sandbox"],
        order_by="submitted_at desc",
        limit=SHOWN_ATTEMPTS,
    )


def check_submit_permission(doctype, docname):
    if doctype not in SUPPORTED_DOCTYPES:
        frappe.throw(_("Unsupported document type for FBR: {0}").format(doctype))
    frappe.has_permission(doctype, "submit", doc=docname, throw=True)
