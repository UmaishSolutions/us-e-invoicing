"""Bring statuses, queue entries and logs into the form that version 1.8 works with."""

import json
import re

import frappe
from frappe.utils import cint, cstr, now_datetime

from fbr_e_invoicing.api.fbr_client import FAILURE_BY_HTTP_STATUS, UNCONFIRMED, describe_lost_answer
from fbr_e_invoicing.api.fbr_errors import as_text, get_messages
from fbr_e_invoicing.api.fbr_setup import get_reporting_start
from fbr_e_invoicing.api.fbr_status import SUPPORTED_DOCTYPES, get_invoice, is_reported
from fbr_e_invoicing.utils import get_enabled_companies, is_production

BATCH_SIZE = 500
# In an error of an older version, each of these proves that FBR did not get the invoice. The
# first one comes from `requests`, which only says it if there was no connection at all.
NEVER_SENT = (
    "Max retries exceeded",
    "is not set on Company",
    "does not match its Mode",
    "no longer submitted",
)


def execute():
    normalise_statuses()
    update_queue()
    mark_lost_answers()
    update_logs()
    mark_tests_of_sandbox_companies()
    set_reporting_start()


def normalise_statuses():
    """The status is a Select now. Until now it was whatever FBR had written."""
    for doctype in SUPPORTED_DOCTYPES:
        options = frappe.get_meta(doctype).get_field("custom_fbr_status").options.strip().split("\n")
        # "like" finds "valid" as well as "Valid", on every database.
        for option in options:
            _set_status(doctype, option, custom_fbr_status=["like", option])
        for status, has_number in (("Valid", "set"), ("Error", "not set")):
            _set_status(
                doctype,
                status,
                custom_fbr_status=["not in", ["", *options]],
                custom_fbr_invoice_number=["is", has_number],
            )


def _set_status(doctype, status, **filters):
    frappe.db.set_value(doctype, filters, "custom_fbr_status", status, update_modified=False)


def update_queue():
    """Only what FBR cannot have is sent again. Somebody has to look up the rest first."""
    for item in frappe.get_all(
        "FBR Queue",
        fields=["name", "status", "document_type", "document_name", "retry_count", "error_message"],
    ):
        invoice = get_invoice(item.document_type, item.document_name)
        if not invoice or invoice.docstatus != 1 or item.status == "Completed" or is_reported(invoice):
            frappe.db.delete("FBR Queue", {"name": item.name})
            continue
        # Older versions wrapped the error in other text and added FBR's whole answer.
        error = cstr(item.error_message).split(" | full_response=")[0]
        error = error.removeprefix("FBR validation failed (status=Error) | ")
        is_new = item.status == "Pending" and not cint(item.retry_count)
        if is_new or (item.status != "Processing" and is_safe_to_send(error)):
            values = {"status": "Pending", "next_retry_at": now_datetime(), "error_message": error}
        else:
            values = get_lost_answer(error)
        values["company"] = invoice.company
        frappe.db.set_value("FBR Queue", item.name, values, update_modified=False)


def is_safe_to_send(error):
    """Whether FBR cannot have recorded an invoice, going by the error of an older version."""
    if answer := re.search(r"FBR API error HTTP (\d+)", error):
        return FAILURE_BY_HTTP_STATUS.get(cint(answer[1])) != UNCONFIRMED
    return any(text in error for text in NEVER_SENT)


def get_lost_answer(error):
    return {
        "status": "Failed",
        "next_retry_at": None,
        "failure_type": UNCONFIRMED,
        "error_message": describe_lost_answer(error),
    }


def mark_lost_answers():
    """Older versions removed the entry of an invoice after its last attempt."""
    queued = set(frappe.get_all("FBR Queue", fields=["document_type", "document_name"], as_list=True))
    for company in get_enabled_companies():
        if not is_production(company):
            continue
        for doctype in SUPPORTED_DOCTYPES:
            for invoice in frappe.get_all(
                doctype,
                filters={
                    "company": company,
                    "docstatus": 1,
                    "custom_fbr_status": "Error",
                    "custom_fbr_invoice_number": ["is", "not set"],
                },
                fields=["name", "custom_fbr_response"],
            ):
                error = as_text(get_messages(cstr(invoice.custom_fbr_response)))
                if (doctype, invoice.name) in queued or is_safe_to_send(error):
                    continue
                frappe.get_doc(
                    {
                        "doctype": "FBR Queue",
                        "document_type": doctype,
                        "document_name": invoice.name,
                        "company": company,
                        "created_at": now_datetime(),
                        **get_lost_answer(error),
                    }
                ).insert(ignore_permissions=True)


def update_logs():
    """Fill in the Company, and mark what was only a test.

    Only invoices for FBR's test system carry a scenario. It is part of the encrypted payload.
    """
    last_name = ""
    while names := frappe.get_all(
        "FBR Logs",
        filters={"name": [">", last_name]},
        order_by="name asc",
        limit=BATCH_SIZE,
        pluck="name",
    ):
        last_name = names[-1]
        for name in names:
            _update_log(frappe.get_doc("FBR Logs", name))
        # Many large records, each batch is complete in itself.
        frappe.db.commit()  # nosemgrep


def _update_log(log):
    invoice = get_invoice(log.document_type, log.document_name)
    scenario = _get_scenario(log.request_payload)
    values = {}
    if invoice and not log.company:
        values["company"] = invoice.company
    if scenario:
        values.update(sandbox=1, scenario_id=scenario)
    if values:
        frappe.db.set_value("FBR Logs", log.name, values, update_modified=False)
    number = log.fbr_invoice_number
    if scenario and number and invoice and invoice.custom_fbr_invoice_number == number:
        frappe.db.set_value(
            log.document_type, log.document_name, "custom_fbr_sandbox", 1, update_modified=False
        )


def _get_scenario(payload):
    try:
        payload = json.loads(payload or "{}")
    except ValueError:
        # Not readable any more, see FBR Logs.
        return None
    return payload.get("scenarioId") if isinstance(payload, dict) else None


def mark_tests_of_sandbox_companies():
    """A Company that is still testing has reported nothing for real."""
    for company in get_enabled_companies():
        if is_production(company):
            continue
        for doctype in SUPPORTED_DOCTYPES:
            frappe.db.set_value(
                doctype,
                {"company": company, "custom_fbr_invoice_number": ["is", "set"]},
                "custom_fbr_sandbox",
                1,
                update_modified=False,
            )


def set_reporting_start():
    for company in get_enabled_companies():
        if is_production(company):
            frappe.db.set_value(
                "Company",
                company,
                "custom_fbr_reporting_since",
                get_reporting_start(company),
                update_modified=False,
            )
