"""Telling people about invoices and problems that need them."""

import frappe
from frappe import _
from frappe.desk.doctype.notification_log.notification_log import enqueue_create_notification
from frappe.utils import (
    add_to_date,
    cint,
    cstr,
    escape_html,
    formatdate,
    get_url,
    get_url_to_form,
    now_datetime,
    split_emails,
)
from frappe.utils.user import get_users_with_role

from fbr_e_invoicing.utils import get_company_field, get_setting, is_live

STAFF_ROLE = "Accounts Manager"
# A whole batch can fail for the same reason. The daily summary has the rest.
MAX_PER_HOUR = 10
MAX_IN_SUMMARY = 20


def notify(users, subject, message, doctype, name):
    """A notification in ERPNext."""
    enqueue_create_notification(
        # Version 16 looks for the email address, later versions also for the user.
        [*users, *get_emails(users)],
        {
            "type": "Alert",
            "document_type": doctype,
            "document_name": name,
            "subject": subject,
            "email_content": message,
            "from_user": "Administrator",
        },
    )


def get_emails(users):
    """Not the names of the users: from version 17 on they are no email addresses."""
    if not users:
        return []
    return frappe.get_all(
        "User", filters={"name": ["in", users], "email": ["is", "set"]}, order_by="name", pluck="email"
    )


def tell_submitter(item, subject, message):
    """Tell the user who queued an invoice that FBR did not take it."""
    if not cint(get_setting("notify_submitter")) or item.owner == "Guest":
        return
    sent = frappe.db.count(
        "Notification Log",
        {
            "for_user": item.owner,
            "document_type": item.document_type,
            "type": "Alert",
            "creation": [">", add_to_date(now_datetime(), hours=-1)],
        },
    )
    if sent < MAX_PER_HOUR:
        notify([item.owner], subject, to_html(message), item.document_type, item.document_name)


def tell_staff(company, subject, lines, doctype, name, details=""):
    """Tell the accounts managers in ERPNext, and by email if an email account is set up."""
    users = [
        user
        for user in get_users_with_role(STAFF_ROLE)
        if frappe.has_permission("Company", doc=company, user=user)
    ]
    message = to_html("\n".join(line for line in lines if line))
    if users:
        notify(users, subject, message, doctype, name)
    recipients = get_staff_emails(company) or get_emails(users)
    if not recipients:
        return
    link = f'<a href="{get_url_to_form(doctype, name)}">{escape_html(name)}</a>'
    try:
        frappe.sendmail(
            recipients=recipients,
            subject=subject,
            message=f"{message}<br><br>{details or link}",
        )
    except frappe.QueryDeadlockError:
        # The database has undone more than this email, so whoever asked for it has to know.
        raise
    except Exception:
        frappe.clear_last_message()
        frappe.log_error(title="FBR: alert not emailed", message=frappe.get_traceback())


def get_staff_emails(company):
    """The addresses on the FBR tab of the Company."""
    return split_emails(cstr(get_company_field(company, "custom_fbr_alert_emails")).replace("\n", ","))


def to_html(text):
    return "<br>".join(escape_html(line) for line in cstr(text).splitlines())


# ============================================================
# DAILY SUMMARY
# ============================================================


def send_daily_summary():
    """Every morning, for each Company with invoices that FBR should have but does not."""
    from fbr_e_invoicing.utils import get_enabled_companies

    if not cint(get_setting("daily_summary")):
        return
    for company in get_enabled_companies():
        if not is_live(company):
            continue
        try:
            _send_summary(company)
            # One Company that fails must not take back the summary of another.
            frappe.db.commit()  # nosemgrep
        except Exception:
            frappe.db.rollback()
            frappe.log_error(title=f"FBR: summary for {company}", message=frappe.get_traceback())


def _send_summary(company):
    from fbr_e_invoicing.api.fbr_dashboard import get_attention_list, get_open_counts

    counts = get_open_counts(company)
    lines = [
        text.format(counts[key])
        for key, text in (
            ("rejected", _("{0} rejected: correct the cause and send them again.")),
            ("unconfirmed", _("{0} without an answer from FBR: look them up in IRIS.")),
            ("failed", _("{0} could not be sent after several attempts.")),
            ("not_reported", _("{0} not reported to FBR yet.")),
            ("waiting", _("{0} waiting for the connection to FBR.")),
        )
        if counts[key]
    ]
    if not lines:
        return
    details = f'<a href="{get_url("/desk/fbr-dashboard")}">{_("Open the FBR Dashboard")}</a>'
    if rows := get_attention_list(company, limit=MAX_IN_SUMMARY):
        more = sum(counts.values()) - len(rows)
        note = f"<p>{_('And {0} more.').format(more)}</p>" if more > 0 else ""
        details = f"{_get_table(rows)}{note}<br>{details}"
    tell_staff(
        company,
        _("FBR: invoices of {0} need attention").format(company),
        lines,
        "Company",
        company,
        details=details,
    )


def _get_table(invoices):
    headings = (_("Invoice"), _("Date"), _("Customer"), _("Reason"))
    rows = [
        (
            f'<a href="{get_url_to_form(row.doctype, row.name)}">{escape_html(row.name)}</a>',
            formatdate(row.posting_date),
            escape_html(cstr(row.customer_name)),
            escape_html(cstr(row.message)),
        )
        for row in invoices
    ]
    # Email programs know no style sheets.
    cell = 'align="left" valign="top" style="border-bottom: 1px solid #d1d5db; padding: 6px 12px 6px 0"'
    head = "".join(f"<th {cell}>{escape_html(heading)}</th>" for heading in headings)
    body = "".join(f"<tr>{''.join(f'<td {cell}>{value}</td>' for value in row)}</tr>" for row in rows)
    return f'<table cellspacing="0" style="border-collapse: collapse"><tr>{head}</tr>{body}</table>'
