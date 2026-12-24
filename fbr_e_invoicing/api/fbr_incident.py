"""Failures of the invoicing system and their report to FBR.

Rule 150R(6) of the Sales Tax Rules wants the software to notice errors and inconsistent
actions, to alert the Board and to keep a log. Rule 150XA wants operational failures,
damage and tampering reported to the Board and the Commissioner within 24 hours, with
reasons and evidence.

FBR has published no interface for such alerts, so a report is an email with a PDF, or the
same PDF handed in by other means. Every FBR Incident is one entry of the log.
"""

import frappe
from frappe import _
from frappe.utils import (
    add_to_date,
    cint,
    cstr,
    format_datetime,
    get_datetime,
    now_datetime,
    time_diff_in_seconds,
)
from frappe.utils.pdf import get_pdf

from fbr_e_invoicing.api import fbr_client
from fbr_e_invoicing.api.fbr_alerts import get_staff_emails, tell_staff
from fbr_e_invoicing.utils import is_live

OPERATIONAL_FAILURE = "Operational Failure"
TAMPERING = "Tampering"
INCONSISTENT_DATA = "Inconsistent Data"

OPEN = "Open"
REPORTED = "Reported"
NO_REPORT_NEEDED = "No Report Needed"

REPORT_WITHIN_HOURS = 24
REMIND_BEFORE_HOURS = 6
REPORT_TEMPLATE = "fbr_e_invoicing/templates/includes/fbr_failure_report.html"
REPORT_FILE_PREFIX = "FBR-Report-"
MAX_LISTED_INVOICES = 50

# Endings of an attempt that say something about the connection to FBR.
CONNECTION_FAILURES = {*fbr_client.NOT_SENT, fbr_client.HTTP_ERROR, fbr_client.UNCONFIRMED}
ANSWERED_BY_FBR = {"", fbr_client.BUSINESS_INVALID, fbr_client.HTTP_VALIDATION_ERROR}


def get_report_deadline(started_on):
    return add_to_date(get_datetime(started_on), hours=REPORT_WITHIN_HOURS)


# ============================================================
# NOTICING PROBLEMS
# ============================================================


def note_submission_result(company, doctype, docname, result):
    """Called by the queue after each attempt to send an invoice."""
    failure_type = result["failure_type"]
    failed = failure_type in CONNECTION_FAILURES
    if not (failed or failure_type in ANSWERED_BY_FBR) or not is_live(company):
        return

    ongoing = frappe.db.get_value(
        "FBR Incident",
        {
            "company": company,
            "incident_type": OPERATIONAL_FAILURE,
            "detected_automatically": 1,
            "restored_on": ["is", "not set"],
        },
    )
    if failed and not ongoing:
        record_incident(
            company,
            OPERATIONAL_FAILURE,
            _("Invoices could not be sent to FBR. The first one was {0} {1}.").format(_(doctype), docname),
            reason=cstr(result.get("error"))[:500],
        )
    elif ongoing and not failed:
        doc = frappe.get_doc("FBR Incident", ongoing)
        doc.restored_on = now_datetime()
        doc.save(ignore_permissions=True)


def record_incident(company, incident_type, description, reason="", reference=None):
    """Log a problem the app noticed by itself.

    One entry per document it was found in, however often it is found again. What is new there is
    added to the entry, or becomes another one if that has been dealt with already.
    """
    if reference:
        existing = frappe.get_all(
            "FBR Incident",
            filters={
                "reference_doctype": reference.doctype,
                "reference_name": reference.name,
                "incident_type": incident_type,
            },
            fields=["name", "status", "description"],
            order_by="creation desc",
        )
        known = {line for row in existing for line in cstr(row.description).splitlines()}
        new = [line for line in description.splitlines() if line not in known]
        if existing and not new:
            return existing[0].name
        description = "\n".join(new)
        if existing and existing[0].status == OPEN:
            doc = frappe.get_doc("FBR Incident", existing[0].name)
            doc.description = f"{doc.description}\n{description}"
            # Staff have only been told about the first part.
            doc.alerted_on = doc.reminded_on = None
            return doc.save(ignore_permissions=True).name
    doc = frappe.get_doc(
        {
            "doctype": "FBR Incident",
            "company": company,
            "incident_type": incident_type,
            "detected_automatically": 1,
            "started_on": now_datetime(),
            "description": description,
            "reason": reason,
            "reference_doctype": reference.doctype if reference else None,
            "reference_name": reference.name if reference else None,
        }
    )
    return doc.insert(ignore_permissions=True).name


# ============================================================
# FOLLOWING THEM UP
# ============================================================


def check_incidents():
    """Every 15 minutes: alert staff, watch the 24 hours, report automatically if asked to."""
    for name in frappe.get_all("FBR Incident", filters={"status": OPEN}, pluck="name"):
        _run_safely(_follow_up_open, name)
    for name in frappe.get_all(
        "FBR Incident",
        filters={
            "status": REPORTED,
            "last_sent_on": [">", add_to_date(now_datetime(), days=-60)],
        },
        pluck="name",
    ):
        _run_safely(_follow_up_sent, name)


def _run_safely(method, name):
    """One incident that fails must not keep the others from being followed up."""
    save_point = f"fbr_{frappe.generate_hash(length=8)}"
    frappe.db.savepoint(save_point)
    try:
        method(frappe.get_doc("FBR Incident", name))
    except frappe.QueryDeadlockError:
        # The database has undone everything since the last commit. The next run starts over.
        raise
    except Exception:
        frappe.db.rollback(save_point=save_point)
        frappe.log_error(title=f"FBR Incident {name}", message=frappe.get_traceback())


def _follow_up_open(doc):
    now = now_datetime()
    if doc.alerted_on:
        if _is_report_overdue_to_send(doc):
            _run_safely(send_report, doc.name)
            return
        if not doc.reminded_on and now >= add_to_date(
            get_datetime(doc.report_by), hours=-REMIND_BEFORE_HOURS
        ):
            _alert_staff(
                doc,
                _("Report due by {0}: {1} at {2}").format(
                    format_datetime(doc.report_by), _(doc.incident_type), doc.company
                ),
            )
            doc.db_set("reminded_on", now, update_modified=False)
        return

    company = frappe.get_cached_doc("Company", doc.company)
    is_outage = cint(doc.detected_automatically) and doc.incident_type == OPERATIONAL_FAILURE
    if is_outage:
        until = get_datetime(doc.restored_on) if doc.restored_on else now
        minutes = time_diff_in_seconds(until, doc.started_on) / 60
        limit = cint(company.get("custom_fbr_report_after"))
        if minutes < limit:
            if doc.restored_on:
                doc.status = NO_REPORT_NEEDED
                doc.no_report_reason = _(
                    "It lasted {0} minutes. The Company reports failures from {1} minutes."
                ).format(int(minutes), limit)
                doc.save(ignore_permissions=True)
            return

    # Only an outage speaks for itself. Anything else needs a person to look first.
    if is_outage and _reports_automatically(company):
        _run_safely(send_report, doc.name)
        doc.reload()
    _alert_staff(doc, _("{0} at {1}").format(_(doc.incident_type), doc.company))
    doc.db_set("alerted_on", now, update_modified=False)


def _is_report_overdue_to_send(doc):
    """The report of an outage could not be emailed, probably because nothing worked. Once the
    connection is back it is tried again, one more time."""
    return bool(
        doc.restored_on
        and not doc.last_sent_on
        and cint(doc.detected_automatically)
        and doc.incident_type == OPERATIONAL_FAILURE
        and _reports_automatically(frappe.get_cached_doc("Company", doc.company))
        and not frappe.db.exists(
            "File",
            {
                "attached_to_doctype": doc.doctype,
                "attached_to_name": doc.name,
                "file_name": ["like", f"{REPORT_FILE_PREFIX}%"],
                "creation": [">", doc.restored_on],
            },
        )
    )


def _follow_up_sent(doc):
    failed = frappe.db.exists(
        "Email Queue",
        {
            "reference_doctype": doc.doctype,
            "reference_name": doc.name,
            "status": "Error",
            "creation": [">=", add_to_date(get_datetime(doc.last_sent_on), minutes=-1)],
        },
    )
    if failed and doc.reported_through == "Email":
        doc.update({"status": OPEN, "reported_on": None, "reported_through": "", "last_sent_on": None})
        doc.save(ignore_permissions=True)
        _alert_staff(doc, _("The report to FBR could not be emailed: {0}").format(doc.name), failed)
        return
    if (
        cint(doc.detected_automatically)
        and doc.incident_type == OPERATIONAL_FAILURE
        and doc.restored_on
        and get_datetime(doc.restored_on) > get_datetime(doc.last_sent_on)
        and _reports_automatically(frappe.get_cached_doc("Company", doc.company))
    ):
        send_report(doc)


def _reports_automatically(company):
    return company.get("custom_fbr_failure_reports") == "Automatic"


def _alert_staff(doc, subject, details=""):
    tell_staff(
        doc.company,
        subject,
        (
            doc.description,
            _("Status: {0}").format(_(doc.status)),
            _("Report to FBR by: {0}").format(format_datetime(doc.report_by)),
            details,
        ),
        doc.doctype,
        doc.name,
    )


# ============================================================
# REPORTING TO FBR
# ============================================================


def send_report(doc):
    """Email the report of rule 150XA to the Board and the Commissioner.

    `doc` is an FBR Incident or its name. Sending again, for example once the system works
    again, leaves the time of the first report in place.
    """
    if isinstance(doc, str):
        doc = frappe.get_doc("FBR Incident", doc)
    company = frappe.get_cached_doc("Company", doc.company)
    recipients = [
        cstr(company.get(fieldname)).strip()
        for fieldname in ("custom_fbr_board_email", "custom_fbr_commissioner_email")
        if cstr(company.get(fieldname)).strip()
    ]
    if not recipients:
        frappe.throw(
            _(
                "On the FBR tab of Company {0}, enter the email addresses of FBR and the Commissioner. "
                "Or print the report, hand it in yourself and use Mark as Reported."
            ).format(doc.company)
        )
    if not cstr(doc.reason).strip():
        frappe.throw(_("Enter the Reason. Rule 150XA asks for it."))

    evidence = frappe.get_all(
        "File",
        filters={
            "attached_to_doctype": doc.doctype,
            "attached_to_name": doc.name,
            "file_name": ["not like", f"{REPORT_FILE_PREFIX}%"],
        },
        pluck="name",
    )
    subject = _("Report under rule 150XA of the Sales Tax Rules 2006: {0}, {1}, NTN {2}").format(
        doc.incident_type, company.company_name, company.tax_id or "-"
    )
    if doc.restored_on:
        subject = _("{0} (working again)").format(subject)
    frappe.sendmail(
        recipients=recipients,
        cc=get_staff_emails(doc.company),
        subject=subject,
        message=_render_report(doc, for_email=True),
        attachments=[{"fid": name} for name in [_attach_report(doc), *evidence]],
        reference_doctype=doc.doctype,
        reference_name=doc.name,
        expose_recipients="header",
        add_unsubscribe_link=0,
    )

    now = now_datetime()
    doc.last_sent_on = now
    if doc.status != REPORTED:
        doc.update(
            {
                "status": REPORTED,
                "reported_on": now,
                "reported_through": "Email",
                "reported_to": "\n".join(recipients),
                "no_report_reason": "",
            }
        )
    doc.save(ignore_permissions=True)


def _render_report(doc, for_email=False):
    # A file of this app.
    return frappe.render_template(REPORT_TEMPLATE, {"doc": doc, "for_email": for_email})  # nosemgrep


def _attach_report(doc):
    """The PDF exactly as it was sent, kept with the incident."""
    # Not `frappe.get_print`: version 16 loads its styles from the site's own web address,
    # which the server may not reach while the network is down.
    content = get_pdf(_render_report(doc))
    return (
        frappe.get_doc(
            {
                "doctype": "File",
                "file_name": f"{REPORT_FILE_PREFIX}{doc.name}-{now_datetime():%Y%m%d-%H%M%S}.pdf",
                "attached_to_doctype": doc.doctype,
                "attached_to_name": doc.name,
                "is_private": 1,
                "content": content,
            }
        )
        .insert(ignore_permissions=True)
        .name
    )


def get_affected_invoices(doc):
    """The evidence from FBR Logs: which invoices failed during an operational failure."""
    if doc.incident_type != OPERATIONAL_FAILURE:
        return frappe._dict(total=0, rows=[])
    attempts = frappe.get_all(
        "FBR Logs",
        filters={
            "status": "Error",
            # An attempt is logged just before its incident is.
            "submitted_at": [
                "between",
                [
                    add_to_date(get_datetime(doc.started_on), minutes=-2),
                    get_datetime(doc.restored_on) if doc.restored_on else now_datetime(),
                ],
            ],
        },
        fields=["document_type", "document_name", "submitted_at", "validation_errors"],
        order_by="submitted_at",
    )
    invoices = {}
    for doctype in {row.document_type for row in attempts}:
        names = {row.document_name for row in attempts if row.document_type == doctype}
        for invoice in frappe.get_all(
            doctype,
            filters={"name": ["in", list(names)], "company": doc.company},
            fields=["name", "custom_fbr_invoice_number"],
        ):
            invoices[(doctype, invoice.name)] = frappe._dict(
                doctype=doctype,
                name=invoice.name,
                fbr_invoice_number=invoice.custom_fbr_invoice_number,
                attempts=0,
            )
    for row in attempts:
        if entry := invoices.get((row.document_type, row.document_name)):
            entry.attempts += 1
            entry.setdefault("first_attempt", row.submitted_at)
            entry.error = cstr(row.validation_errors)[:200]
    rows = sorted(invoices.values(), key=lambda entry: entry.first_attempt)
    return frappe._dict(
        total=len(rows),
        uploaded=sum(bool(row.fbr_invoice_number) for row in rows),
        rows=rows[:MAX_LISTED_INVOICES],
    )
