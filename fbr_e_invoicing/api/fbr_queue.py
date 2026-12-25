"""The queue between ERPNext and FBR.

An invoice waits here until FBR has answered. One background job per Company sends what is
due, one invoice at a time:

    Pending --> Processing --> gone: accepted or rejected, the answer is on the invoice
       ^            |
       +-- again ---+--------> Failed: a person has to look at it

Reporting an invoice twice is worse than reporting it late. So whatever may have reached FBR
without an answer coming back is `UNCONFIRMED`, and never sent again without being asked to.
"""

import json
from time import monotonic

import frappe
from frappe import _
from frappe.utils import add_to_date, cint, cstr, format_time, get_datetime, now_datetime
from frappe.utils.background_jobs import is_job_enqueued

from fbr_e_invoicing.api.build_fbr_payload import get_not_reportable_reason
from fbr_e_invoicing.api.fbr_alerts import tell_submitter
from fbr_e_invoicing.api.fbr_client import NOT_SENT, REJECTED, UNCONFIRMED, get_failure
from fbr_e_invoicing.api.fbr_incident import note_submission_result
from fbr_e_invoicing.api.fbr_status import (
    ERROR,
    check_submit_permission,
    get_invoice,
    is_reported,
)
from fbr_e_invoicing.api.fbr_submission import (
    WAITING,
    announce,
    clear_answer,
    save_answer,
    save_kept_answer,
    submit_single_invoice,
)
from fbr_e_invoicing.utils import get_first_wait_minutes, get_max_attempts, is_fbr_enabled

PENDING, PROCESSING, FAILED = "Pending", "Processing", "Failed"

# After a connection problem the other invoices of the Company wait as well, instead of each
# running into the same problem. The scheduler then tries again with one of them.
PAUSE_SECONDS = 4 * 60
MAX_WAIT_MINUTES = 4 * 60
MAX_FAILURES_IN_A_ROW = 3
WORKER_SECONDS = 60
# New sales go before a backlog, because the customer is waiting for the receipt.
NEW_SALE_MINUTES = 10
STUCK_AFTER_MINUTES = 30
CLOSING_MINUTES = 15


# ============================================================
# ADDING INVOICES
# ============================================================


@frappe.whitelist(methods=["POST"])
def post_invoice_to_fbr(doctype: str, docname: str, confirmed: bool = False):
    """Send an invoice now, also if it waits for its next attempt or for a person.

    FBR may have it already if its answer was lost. Then it takes somebody who has looked it up
    in IRIS and says so with `confirmed`. Without that the state is "needs_attention".
    """
    check_submit_permission(doctype, docname)
    send_again = cint(confirmed) or not is_unconfirmed(doctype, docname)
    return {"state": queue_invoice(doctype, docname, send_again=bool(send_again))}


@frappe.whitelist(methods=["POST"])
def add_to_queue(doctype: str, docname: str):
    """Add an invoice to the queue. One that needs a person is left alone."""
    check_submit_permission(doctype, docname)
    return {"state": queue_invoice(doctype, docname)}


@frappe.whitelist(methods=["POST"])
def post_invoices_to_fbr(doctype: str, docnames: list[str] | str, confirmed: bool = False):
    """Send several invoices now. Returns which ones were queued, and why others were not."""
    names = dict.fromkeys(frappe.parse_json(docnames))
    return post_many([(doctype, docname) for docname in names], confirmed=bool(cint(confirmed)))


def post_many(invoices, prepare=None, confirmed=False):
    """`invoices`: [(doctype, name)]. `prepare` gets each one before it is queued.

    One that FBR may have already is only sent again if somebody has looked it up: `confirmed`.
    """
    result = {"queued": [], "skipped": []}
    for doctype, docname in invoices:
        save_point = f"fbr_{frappe.generate_hash(length=8)}"
        frappe.db.savepoint(save_point)
        try:
            check_submit_permission(doctype, docname)
            if prepare:
                prepare(frappe.get_doc(doctype, docname, for_update=True))
            send_again = confirmed or not is_unconfirmed(doctype, docname)
            state = queue_invoice(doctype, docname, send_again=send_again)
            # The next one is read as it is by then: others may be sending invoices as well.
            frappe.db.commit()  # nosemgrep
        except (frappe.ValidationError, frappe.PermissionError, frappe.DoesNotExistError) as error:
            frappe.db.rollback(save_point=save_point)
            frappe.clear_last_message()
            result["skipped"].append({"doctype": doctype, "name": docname, "reason": cstr(error)})
            continue
        if state in ("queued", "processing"):
            result["queued"].append(docname)
        else:
            reason = {
                "already_submitted": _("FBR already has this invoice."),
                "needs_attention": _(
                    "FBR may have it already: its answer was lost. Look it up in IRIS first."
                ),
            }[state]
            result["skipped"].append({"doctype": doctype, "name": docname, "reason": reason})
    return result


def queue_invoice(doctype, docname, send_again=False):
    """Returns "queued", "processing", "already_submitted" or "needs_attention"."""
    doc = frappe.get_doc(doctype, docname, for_update=True)
    if doc.docstatus != 1:
        frappe.throw(_("Only submitted invoices are reported to FBR."))
    if not is_fbr_enabled(doc.company):
        frappe.throw(_("FBR is not enabled on Company {0}").format(doc.company))
    if is_reported(doc):
        return "already_submitted"
    if not cint(doc.get("custom_submit_to_fbr")):
        frappe.throw(_("Submit to FBR is not ticked on this invoice."))
    if reason := get_not_reportable_reason(doc):
        frappe.throw(reason)

    # Two tills that lock an entry which does not exist would block each other. So look first.
    is_queued = frappe.db.exists("FBR Queue", {"document_type": doctype, "document_name": docname})
    item = _get_queue_item(doctype, docname) if is_queued else None
    if item and item.status == PROCESSING:
        return "processing"
    if item and item.status == FAILED and not send_again:
        return "needs_attention"
    now = now_datetime()
    if not item:
        try:
            frappe.get_doc(
                {
                    "doctype": "FBR Queue",
                    "document_type": doctype,
                    "document_name": doc.name,
                    "company": doc.company,
                    "status": PENDING,
                    "created_at": now,
                    "next_retry_at": now,
                }
            ).insert(ignore_permissions=True)
        except frappe.DuplicateEntryError:
            # Somebody else has added it a moment ago.
            frappe.clear_last_message()
            return "queued"
    elif send_again:
        frappe.db.set_value(
            "FBR Queue",
            item.name,
            {
                "status": PENDING,
                "created_at": now,
                "next_retry_at": now,
                "retry_count": 0,
                "failure_type": "",
                "sent_at": None,
            },
        )
    if doc.get("custom_fbr_status"):
        clear_answer(doc)
    if send_again:
        resume(doc.company)
    start_worker(doc.company)
    return "queued"


def _get_queue_item(doctype, docname):
    return frappe.db.get_value(
        "FBR Queue",
        {"document_type": doctype, "document_name": docname},
        ["name", "status", "failure_type"],
        as_dict=True,
        for_update=True,
    )


def is_unconfirmed(doctype, docname):
    return bool(
        frappe.db.exists(
            "FBR Queue",
            {"document_type": doctype, "document_name": docname, "failure_type": UNCONFIRMED},
        )
    )


def check_not_at_fbr(doc):
    """Stop what must wait until it is known whether FBR has the invoice. Returns its entry."""
    item = _get_queue_item(doc.doctype, doc.name)
    if item and item.status == PROCESSING:
        frappe.throw(_("This invoice is being sent to FBR right now. Try again in a minute."))
    if item and item.failure_type == UNCONFIRMED:
        frappe.throw(
            _(
                "FBR may have recorded this invoice, but its answer was lost. Look it up in IRIS "
                "first. If it is there, use FBR > Record FBR Invoice Number. If not, use Not in IRIS "
                "on its entry in the FBR Queue."
            )
        )
    return item


@frappe.whitelist(methods=["POST"])
def note_not_at_fbr(doctype: str, docname: str):
    """Somebody has looked up an invoice whose answer was lost, and FBR does not have it. Nothing is
    sent: it can be corrected, cancelled or posted again."""
    check_submit_permission(doctype, docname)
    item = _get_queue_item(doctype, docname)
    if not item or item.failure_type != UNCONFIRMED:
        frappe.throw(_("This invoice does not wait for somebody to look it up in IRIS."))
    delete_item(item.name)
    comment = _("Looked up in IRIS: FBR does not have this invoice.")
    frappe.get_doc(doctype, docname).add_comment("Info", comment)
    announce(doctype, docname)


def remove_from_queue(doc):
    """The invoice is cancelled, or no longer meant for FBR."""
    if item := check_not_at_fbr(doc):
        delete_item(item.name)


def delete_item(name):
    """Every invoice passes through here, so no copy of the entry is kept."""
    frappe.delete_doc(
        "FBR Queue",
        name,
        force=True,
        ignore_permissions=True,
        ignore_missing=True,
        ignore_on_trash=True,
        delete_permanently=True,
    )


# ============================================================
# PAUSE AFTER CONNECTION PROBLEMS
# ============================================================


def _pause_key(company):
    return f"fbr_pause::{company}"


def pause(company, error):
    message = _("{0}: {1}").format(format_time(now_datetime()), cstr(error)[:500])
    frappe.cache.set_value(_pause_key(company), message, expires_in_sec=PAUSE_SECONDS)


def get_pause(company):
    """Why the invoices of this Company are waiting, or ''."""
    return cstr(frappe.cache.get_value(_pause_key(company)))


def resume(company):
    frappe.cache.delete_value(_pause_key(company))


# ============================================================
# WORKER
# ============================================================


def start_worker(company):
    """Send what is due for this Company as soon as the current transaction is saved."""
    frappe.db.after_commit.add(lambda: _enqueue_worker(company))


def _get_job_ids(company):
    return (f"fbr_queue::{company}", f"fbr_queue::{company}::next")


def _enqueue_worker(company):
    if get_pause(company):
        return
    try:
        # A worker that is running may just have looked for the last time. The second one
        # makes sure, and ends at once if the first is still at it.
        for job_id in _get_job_ids(company):
            if not is_job_enqueued(job_id):
                frappe.enqueue(
                    "fbr_e_invoicing.api.fbr_queue.run_worker",
                    queue="short",
                    job_id=job_id,
                    deduplicate=True,
                    company=company,
                )
                return
    except Exception:
        # The invoice is saved and in the queue: the scheduler takes care of it.
        frappe.log_error(title="FBR Queue: worker not started", message=frappe.get_traceback())


def run_worker(company):
    """Background job: send the invoices of one Company that are due."""
    stop_at = monotonic() + WORKER_SECONDS
    failures = 0
    while is_fbr_enabled(company) and (name := _claim_next(company)):
        failure_type = process_item(name)
        if failure_type in NOT_SENT or failure_type == UNCONFIRMED:
            return
        if failure_type != WAITING:
            failures = 0 if not failure_type or failure_type in REJECTED else failures + 1
        if failures >= MAX_FAILURES_IN_A_ROW:
            pause(company, _("FBR answered several invoices in a row with an error."))
            return
        if monotonic() > stop_at:
            # Give way to other jobs and continue in a new one.
            _enqueue_worker(company)
            return


def _claim_next(company):
    """Mark the next invoice that is due as Processing. One at a time per Company."""
    if frappe.db.exists("FBR Queue", {"company": company, "status": PROCESSING}):
        return None
    now = now_datetime()
    due = {"company": company, "status": PENDING, "next_retry_at": ["<=", now]}
    if closing := get_invoices_being_closed(company):
        due["document_name"] = ["not in", closing]
    new_sales = {
        **due,
        "retry_count": 0,
        "created_at": [">=", add_to_date(now, minutes=-NEW_SALE_MINUTES)],
    }
    for filters in (new_sales, due):
        for name in frappe.get_all(
            "FBR Queue", filters=filters, order_by="created_at asc, name asc", limit=1, pluck="name"
        ):
            if frappe.db.get_value(
                "FBR Queue", {"name": name, "status": PENDING}, "name", for_update=True, skip_locked=True
            ):
                frappe.db.set_value("FBR Queue", name, {"status": PROCESSING, "sent_at": None})
                # From here on nobody else takes it.
                frappe.db.commit()  # nosemgrep
                return name
    return None


def get_invoices_being_closed(company):
    """ERPNext merges the POS Invoices of a shift right now, and stops if one of them changes."""
    closings = frappe.get_all(
        "POS Closing Entry",
        filters={
            "company": company,
            "status": "Queued",
            # One whose job was lost must not hold the invoices back for good.
            "modified": [">", add_to_date(now_datetime(), minutes=-CLOSING_MINUTES)],
        },
        pluck="name",
    )
    if not closings:
        return []
    return frappe.get_all(
        "POS Invoice Reference",
        filters={"parenttype": "POS Closing Entry", "parent": ["in", closings]},
        pluck="pos_invoice",
    )


class _TakenOver(Exception):
    """This entry was given to another worker, because this one seemed to be dead."""


def process_item(name):
    """Send one invoice and record the outcome. Returns the kind of failure, "" if accepted."""
    item = frappe.get_doc("FBR Queue", name)
    if item.status != PROCESSING:
        return ""

    def before_send():
        if frappe.db.get_value("FBR Queue", item.name, "status", for_update=True) != PROCESSING:
            raise _TakenOver
        # If this process dies now, nobody knows whether FBR got the invoice.
        item.db_set("sent_at", now_datetime())
        frappe.db.commit()  # nosemgrep

    try:
        result = submit_single_invoice(
            item.document_type,
            item.document_name,
            attempt=cint(item.retry_count) + 1,
            before_send=before_send,
        )
    except _TakenOver:
        frappe.db.rollback()
        return WAITING
    except Exception as error:
        frappe.db.rollback()
        frappe.log_error(title=f"FBR Queue: {item.document_name}", message=frappe.get_traceback())
        invoice = get_invoice(item.document_type, item.document_name)
        if invoice and is_reported(invoice):
            # FBR has accepted it and that is saved. Only something after it went wrong.
            result = {"failure_type": "", "error": "", "response": {}}
        else:
            result = {
                "failure_type": UNCONFIRMED if item.sent_at else "internal_error",
                "error": cstr(error),
                "response": {},
            }
    if result.get("not_saved"):
        # The scheduler tries again: `recover_dead_items`.
        return result["failure_type"]
    for step in (_record_outcome, _note_connection):
        try:
            step(item, result)
            # Each invoice is complete in itself, and an incident does not hold up its outcome.
            frappe.db.commit()  # nosemgrep
        except Exception:
            # Whatever was accepted has been saved. The scheduler clears up this entry.
            frappe.db.rollback()
            frappe.log_error(title=f"FBR Queue: {item.document_name}", message=frappe.get_traceback())
    return result["failure_type"]


def _note_connection(item, result):
    note_submission_result(item.company, item.document_type, item.document_name, result)


def _record_outcome(item, result):
    failure_type = result["failure_type"]
    error = cstr(result.get("error"))
    if not failure_type or failure_type in REJECTED:
        delete_item(item.name)
        if failure_type:
            tell_submitter(item, _("FBR did not accept {0}").format(item.document_name), error)
        return

    values = {
        "last_retry_at": now_datetime(),
        "failure_type": failure_type,
        "error_message": error,
        "fbr_response": json.dumps(result["response"], indent=2) if result.get("response") else "",
    }
    if failure_type == WAITING:
        values.update(status=PENDING, next_retry_at=add_to_date(None, minutes=get_first_wait_minutes()))
    elif failure_type in NOT_SENT:
        # The invoice is fine, so this does not use up its attempts: it has to be uploaded once
        # FBR can be reached again (rule 150XC). It is due at once, but the pause holds it back.
        values.update(status=PENDING, next_retry_at=now_datetime(), sent_at=None)
        pause(item.company, error)
    else:
        attempts = cint(item.retry_count) + 1
        values["retry_count"] = attempts
        if failure_type == UNCONFIRMED:
            pause(item.company, error)
        if failure_type != UNCONFIRMED and attempts < get_max_attempts():
            values.update(
                status=PENDING,
                next_retry_at=add_to_date(None, minutes=_get_wait_minutes(attempts)),
                sent_at=None,
            )
        else:
            values.update(status=FAILED, next_retry_at=None)
            invoice = frappe._dict(doctype=item.document_type, name=item.document_name, company=item.company)
            save_answer(
                invoice, ERROR, result.get("response") or get_failure(failure_type, error)["response"]
            )
            tell_submitter(item, _("{0} could not be reported to FBR").format(item.document_name), error)
    frappe.db.set_value("FBR Queue", item.name, values)
    announce(item.document_type, item.document_name)


def _get_wait_minutes(attempts):
    """15, 30, 60, 120 minutes and then every 4 hours, with the standard settings."""
    return min(get_first_wait_minutes() * 2 ** (attempts - 1), MAX_WAIT_MINUTES)


# ============================================================
# SCHEDULER
# ============================================================


def process_due_items():
    """Every 5 minutes: send what is due, and clear up what a stopped server left behind."""
    recover_dead_items()
    for company in frappe.get_all(
        "FBR Queue",
        filters={"status": PENDING, "next_retry_at": ["<=", now_datetime()]},
        distinct=True,
        order_by="company",
        pluck="company",
    ):
        start_worker(company)


def recover_dead_items():
    """Invoices whose job no longer runs."""
    stuck_before = add_to_date(now_datetime(), minutes=-STUCK_AFTER_MINUTES)
    for row in frappe.get_all(
        "FBR Queue", filters={"status": PROCESSING}, fields=["name", "company", "modified"]
    ):
        is_running = any(is_job_enqueued(job_id) for job_id in _get_job_ids(row.company))
        if is_running and get_datetime(row.modified) > stuck_before:
            continue
        try:
            _recover(row)
            # One that cannot be cleared up must not hold up the others, nor what is due.
            frappe.db.commit()  # nosemgrep
        except Exception:
            frappe.db.rollback()
            frappe.log_error(title=f"FBR Queue: {row.name}", message=frappe.get_traceback())


def _recover(row):
    item = frappe.get_doc("FBR Queue", row.name, for_update=True)
    if item.status != PROCESSING or item.modified != row.modified:
        return
    invoice = get_invoice(item.document_type, item.document_name)
    if not invoice or invoice.docstatus != 1 or is_reported(invoice):
        delete_item(item.name)
    elif item.sent_at and save_kept_answer(item.document_type, item.document_name, item.sent_at):
        delete_item(item.name)
    elif item.sent_at:
        _record_outcome(
            item,
            {
                "failure_type": UNCONFIRMED,
                "error": _(
                    "The server stopped while this invoice was being sent. FBR may have "
                    "recorded it: look it up in IRIS."
                ),
            },
        )
    else:
        frappe.db.set_value("FBR Queue", item.name, {"status": PENDING, "next_retry_at": now_datetime()})
