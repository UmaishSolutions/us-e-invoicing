"""Sending an invoice to FBR and keeping what came back."""

import json
from time import perf_counter

import frappe
from frappe import _
from frappe.utils import cint, cstr, get_datetime, now_datetime

from fbr_e_invoicing.api import fbr_acceptance, fbr_client
from fbr_e_invoicing.api.build_fbr_payload import (
    build_invoice_payload,
    get_invoice_waited_for,
    get_not_reportable_reason,
    get_reported_rows,
)
from fbr_e_invoicing.api.fbr_errors import as_text, get_messages
from fbr_e_invoicing.api.fbr_signature import sign_invoice
from fbr_e_invoicing.api.fbr_status import (
    ERROR,
    FBR_NUMBER,
    INVALID,
    VALID,
    check_submit_permission,
    is_reported,
    is_till_sale,
)
from fbr_e_invoicing.utils import describe_user, get_company_field, is_fbr_enabled, is_production

WAITING = "waiting"
# Somebody else may be saving the invoice at that moment, the closing of a POS shift for example.
SAVE_ATTEMPTS = 2
LOG_STATUS = {VALID: "Success", INVALID: "Invalid", ERROR: "Error"}


# ============================================================
# WHEN AN INVOICE IS SUBMITTED
# ============================================================


def is_reported_automatically(doc):
    """Sales at a till always, others only if the Company is set to Automatic."""
    return is_till_sale(doc) or (
        get_company_field(doc.company, "custom_fbr_sales_invoice_posting") == "Automatic"
    )


def queue_on_submit(doc, method=None):
    """Report the invoice without being asked to."""
    from fbr_e_invoicing.api.fbr_queue import queue_invoice

    # The reason was already shown to the user during validation. An amended copy of an
    # invoice corrected in IRIS keeps its FBR number and is not sent again.
    if (
        not is_reported_automatically(doc)
        or not (is_fbr_enabled(doc.company) and cint(doc.get("custom_submit_to_fbr")))
        or is_reported(doc)
        or get_not_reportable_reason(doc)
    ):
        return
    try:
        queue_invoice(doc.doctype, doc.name)
        if not is_till_sale(doc):
            frappe.msgprint(_("The invoice is on its way to FBR."), alert=True, indicator="blue")
    except frappe.QueryDeadlockError:
        # The database has already undone the whole sale, so it must not look as if it was saved.
        raise
    except Exception:
        # The sale itself must not fail. The dashboard lists it as not reported.
        frappe.log_error(title=f"FBR Queue: {doc.name}", message=frappe.get_traceback())
        frappe.msgprint(
            _("The invoice could not be added to the FBR Queue. Use FBR > Post to FBR."),
            alert=True,
            indicator="orange",
        )


def queue_when_ticked(doc, method=None):
    """`on_update_after_submit`: Submit to FBR was ticked later than the invoice was submitted."""
    if cint(doc.get("custom_submit_to_fbr")) and doc.has_value_changed("custom_submit_to_fbr"):
        queue_on_submit(doc)


# ============================================================
# SENDING
# ============================================================


def submit_single_invoice(doctype, docname, attempt=1, before_send=None):
    """Send one invoice and save the answer. Only the queue calls this.

    Returns the outcome described in `fbr_client.send`. `not_saved` in it: FBR's answer could
    only be kept in FBR Logs, `save_kept_answer` has to bring it to the invoice.
    """
    started = perf_counter()
    doc = frappe.get_doc(doctype, docname)
    if is_reported(doc):
        return {"failure_type": "", "error": "", "response": {}}
    if doc.docstatus != 1:
        return fbr_client.get_failure(fbr_client.PAYLOAD_ERROR, _("The invoice is no longer submitted."))
    if waited_for := get_invoice_waited_for(doc):
        return {"failure_type": WAITING, "error": _("Waits until FBR has {0}.").format(waited_for)}

    payload = {}
    try:
        if reason := get_not_reportable_reason(doc):
            raise frappe.ValidationError(reason)
        payload = build_invoice_payload(doc, allow_remote=True)
    except frappe.ValidationError as error:
        frappe.clear_last_message()
        result = fbr_client.get_failure(fbr_client.PAYLOAD_ERROR, cstr(error))
    else:
        result = fbr_client.send(
            doc.company, payload, before_send=before_send, row_numbers=_get_row_numbers(doc)
        )

    failure_type = result["failure_type"]
    sandbox = result.get("sandbox", not is_production(doc.company))
    status = VALID if not failure_type else INVALID if failure_type in fbr_client.REJECTED else ERROR
    # FBR's answer comes first: it stays even if something below fails.
    saved = status == ERROR or _save_at_once(doc, status, result["response"], sandbox)
    log = _log_answer(
        doc,
        status,
        payload,
        result["response"],
        sandbox=sandbox,
        status_code=result.get("status_code"),
        attempt=attempt,
        processing_time=round((perf_counter() - started) * 1000, 2),
    )
    frappe.db.commit()  # nosemgrep
    if not saved:
        result.update(
            failure_type=fbr_client.UNCONFIRMED,
            not_saved=bool(log),
            error=_(
                "FBR's answer could not be saved on the invoice. Look the invoice up in IRIS and enter "
                "its number with FBR > Record FBR Invoice Number."
            ),
        )
    return result


def _save_at_once(doc, status, response, sandbox):
    """Save FBR's answer and nothing else. Returns whether that was possible."""
    for attempt in range(1, SAVE_ATTEMPTS + 1):
        try:
            # From here on the database shows the invoice as it is now.
            frappe.db.rollback()
            save_answer(doc, status, response, sandbox)
            frappe.db.commit()  # nosemgrep
            return True
        except Exception:
            frappe.db.rollback()
            if attempt == SAVE_ATTEMPTS:
                frappe.log_error(
                    title=f"FBR: answer for {doc.name} not saved", message=frappe.get_traceback()
                )
    return False


def save_kept_answer(doctype, docname, since):
    """Bring an answer that only FBR Logs has to its invoice. Returns whether there was one."""
    name = frappe.db.get_value(
        "FBR Logs",
        {
            "document_type": doctype,
            "document_name": docname,
            "status": ["in", [LOG_STATUS[VALID], LOG_STATUS[INVALID]]],
            "submitted_at": [">=", since],
        },
        order_by="submitted_at desc",
    )
    if not name:
        return False
    log = frappe.get_doc("FBR Logs", name)
    status = VALID if log.status == LOG_STATUS[VALID] else INVALID
    save_answer(log_to_invoice(log), status, json.loads(log.response_data), sandbox=log.sandbox)
    return True


def log_to_invoice(log):
    return frappe._dict(doctype=log.document_type, name=log.document_name, company=log.company)


def _get_row_numbers(doc):
    return [row.idx for row, _free in get_reported_rows(doc)]


def save_answer(doc, status, response, sandbox=None):
    """Store FBR's answer on the invoice and show it on forms that are open."""
    accepted = status == VALID
    if sandbox is None:
        sandbox = not is_production(doc.company)
    frappe.db.set_value(
        doc.doctype,
        doc.name,
        {
            "custom_fbr_status": status,
            "custom_fbr_invoice_number": cstr(response.get("invoiceNumber")).strip() if accepted else None,
            "custom_fbr_datetime": _parse_datetime(response.get("dated")) if accepted else None,
            "custom_fbr_sandbox": cint(accepted and cint(sandbox)),
            "custom_fbr_response": json.dumps(response, indent=2) if response else "",
        },
        update_modified=False,
    )
    announce(doc.doctype, doc.name)
    if accepted and not cint(sandbox):
        fbr_acceptance.follow_up(doc.doctype, doc.name)


def clear_answer(doc):
    """The invoice is sent again, so what FBR said about it before no longer counts."""
    frappe.db.set_value(
        doc.doctype,
        doc.name,
        {
            "custom_fbr_status": "",
            "custom_fbr_invoice_number": None,
            "custom_fbr_datetime": None,
            "custom_fbr_sandbox": 0,
            "custom_fbr_response": "",
        },
        update_modified=False,
    )
    announce(doc.doctype, doc.name)


def announce(doctype, docname):
    """Refresh the forms and lists that show this invoice."""
    frappe.publish_realtime(
        "fbr_update",
        {"doctype": doctype, "name": docname},
        doctype=doctype,
        docname=docname,
        after_commit=True,
    )
    frappe.publish_realtime(
        "list_update",
        {"doctype": doctype, "name": docname, "user": frappe.session.user},
        doctype=doctype,
        docname=docname,
        after_commit=True,
    )


def _parse_datetime(text):
    try:
        return get_datetime(cstr(text).strip() or None) if text else now_datetime()
    except Exception:
        return now_datetime()


def log_attempt(doc, status, payload, response, **details):
    """One entry in FBR Logs per attempt. What it is about goes on, with or without the entry."""
    save_point = f"fbr_{frappe.generate_hash(length=8)}"
    frappe.db.savepoint(save_point)
    try:
        return _insert_log(doc, status, payload, response, **details)
    except frappe.QueryDeadlockError:
        # The database has undone everything since the last commit, not only this entry.
        raise
    except Exception:
        frappe.db.rollback(save_point=save_point)
        _note_missing_log(doc)


def _log_answer(doc, *args, **details):
    """`log_attempt` right after a commit, when an entry can simply be tried again. Never raises."""
    for last_try in (False, True):
        try:
            return log_attempt(doc, *args, **details)
        except frappe.QueryDeadlockError:
            frappe.db.rollback()
            if last_try:
                _note_missing_log(doc)


def _note_missing_log(doc):
    frappe.log_error(title=f"FBR Logs: {doc.name} not logged", message=frappe.get_traceback())


def _insert_log(doc, status, payload, response, sandbox=None, status_code="", attempt=0, processing_time=0):
    log = frappe.new_doc("FBR Logs")
    log.update(
        {
            "document_type": doc.doctype,
            "document_name": doc.name,
            "company": doc.company,
            "sandbox": cint(not is_production(doc.company) if sandbox is None else sandbox),
            "scenario_id": payload.get("scenarioId"),
            "request_payload": json.dumps(payload, indent=2) if payload else "",
            "response_data": json.dumps(response, indent=2) if response else "",
            "status": LOG_STATUS[status],
            "submitted_at": now_datetime(),
            "fbr_invoice_number": cstr(response.get("invoiceNumber")) if status == VALID else "",
            "response_status_code": cstr(status_code),
            "retry_attempt": attempt,
            "processing_time": processing_time,
            "api_version": cstr(response.get("apiVersion") or response.get("api_version")),
            "validation_errors": "" if status == VALID else as_text(get_messages(response)),
        }
    )
    if status == VALID:
        log.update(sign_invoice(doc.company, log.fbr_invoice_number, log.request_payload))
    log.insert(ignore_permissions=True)
    return log.name


# ============================================================
# ASKING FBR WITHOUT REPORTING
# ============================================================


@frappe.whitelist(methods=["POST"])
def validate_with_fbr(doctype: str, docname: str):
    """Let FBR check an invoice. It is not recorded there."""
    check_submit_permission(doctype, docname)
    doc = frappe.get_doc(doctype, docname)
    if reason := get_not_reportable_reason(doc):
        frappe.throw(reason)

    payload = build_invoice_payload(doc, allow_remote=True)
    result = fbr_client.send(doc.company, payload, validate_only=True, row_numbers=_get_row_numbers(doc))
    messages = get_messages(result["response"]) if result["failure_type"] else []
    return {
        "valid": not result["failure_type"],
        "messages": messages,
        "errors": as_text(messages).splitlines(),
        "warnings": _get_live_warnings(payload, doc.company),
    }


def _get_live_warnings(payload, company):
    from fbr_e_invoicing.api.fbr_reference import (
        get_active_taxpayer_status,
        get_live_document_types,
    )

    warnings = []
    types = {row["label"].casefold() for row in get_live_document_types(company)}
    if types and payload["invoiceType"].casefold() not in types:
        warnings.append(_("FBR's list of document types has no {0}.").format(payload["invoiceType"]))
    if (
        payload["buyerRegistrationType"] == "Registered"
        and not any(item["furtherTax"] for item in payload["items"])
        and get_active_taxpayer_status(payload["buyerNTNCNIC"], company) == "Inactive"
    ):
        warnings.append(
            _("The buyer is not on FBR's Active Taxpayers List. Further Tax usually applies to them as well.")
        )
    return warnings


# ============================================================
# AFTER AN ANSWER WAS LOST
# ============================================================


@frappe.whitelist(methods=["POST"])
def record_fbr_invoice_number(doctype: str, docname: str, fbr_invoice_number: str, generated_on: str):
    """Enter the number an invoice has at FBR, after its answer did not arrive.

    Nothing is sent to FBR. The number must have been looked up in IRIS.
    """
    check_submit_permission(doctype, docname)
    doc = frappe.get_doc(doctype, docname, for_update=True)
    number = cstr(fbr_invoice_number).strip().upper()
    if doc.docstatus != 1 or not is_fbr_enabled(doc.company):
        frappe.throw(_("Only submitted invoices of a Company that uses FBR can get a number."))
    if is_reported(doc):
        frappe.throw(
            _("This invoice already has the FBR Invoice Number {0}.").format(doc.custom_fbr_invoice_number)
        )
    check_invoice_number(doc, number)
    generated_on = get_datetime(generated_on)
    if generated_on > now_datetime() or generated_on.date() < get_datetime(doc.creation).date():
        frappe.throw(_("The date at FBR must be between the creation of the invoice and now."))

    queue = frappe.db.get_value(
        "FBR Queue",
        {"document_type": doctype, "document_name": docname},
        ["name", "status"],
        as_dict=True,
        for_update=True,
    )
    if queue and queue.status == "Processing":
        frappe.throw(_("This invoice is being sent to FBR right now. Try again in a minute."))

    response = {
        "invoiceNumber": number,
        "dated": cstr(generated_on),
        "validationResponse": {"status": VALID},
        "recorded_by": describe_user(),
        "note": "Looked up in IRIS because FBR's answer did not arrive.",
    }
    save_answer(doc, VALID, response)
    log_attempt(doc, VALID, _get_last_payload(doc), response)
    if queue:
        frappe.delete_doc(
            "FBR Queue", queue.name, ignore_permissions=True, ignore_on_trash=True, delete_permanently=True
        )
    doc.add_comment("Info", _("FBR Invoice Number {0} entered by hand.").format(number))


def check_invoice_number(doc, number):
    from fbr_e_invoicing.api.fbr_reference import normalise_tax_id

    if not FBR_NUMBER.fullmatch(number):
        frappe.throw(
            _(
                "This is not an FBR Invoice Number. It consists of the seller's NTN or CNIC, the "
                "letters DI and 13 digits, for example 7000007DI1747119701593."
            )
        )
    seller = normalise_tax_id(frappe.db.get_value("Company", doc.company, "tax_id"))
    if seller and not number.startswith(f"{seller}DI"):
        frappe.throw(_("The number does not belong to this seller: it has to start with {0}.").format(seller))
    for doctype in ("Sales Invoice", "POS Invoice"):
        used_by = frappe.db.get_value(
            doctype, {"custom_fbr_invoice_number": number, "docstatus": 1, "name": ["!=", doc.name]}
        )
        if used_by:
            frappe.throw(_("{0} already has this number.").format(used_by))


def _get_last_payload(doc):
    """What was sent when the answer got lost."""
    name = frappe.db.get_value(
        "FBR Logs",
        {
            "document_type": doc.doctype,
            "document_name": doc.name,
            "status": "Error",
            "request_payload": ["is", "set"],
        },
        order_by="submitted_at desc",
    )
    if name:
        try:
            return json.loads(frappe.get_doc("FBR Logs", name).request_payload)
        except ValueError:
            pass
    return build_invoice_payload(doc)
