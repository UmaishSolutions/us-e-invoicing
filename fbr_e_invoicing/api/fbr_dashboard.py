"""What the FBR Dashboard, the number cards and the daily summary show.

Everything is read as the current user, so nobody sees more here than in the lists.
"""

from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import (
    add_days,
    cint,
    cstr,
    flt,
    formatdate,
    get_first_day,
    getdate,
    nowdate,
)
from frappe.utils.scheduler import is_scheduler_inactive

from fbr_e_invoicing.api.build_fbr_payload import (
    RETURN_NOTE_TYPES,
    RETURN_POSTING_FIELD,
    get_not_reportable_reason,
)
from fbr_e_invoicing.api.fbr_client import UNCONFIRMED as NO_ANSWER
from fbr_e_invoicing.api.fbr_correction import CANCELLED_ONLY_HERE, get_correction_allowance
from fbr_e_invoicing.api.fbr_errors import as_text, get_messages
from fbr_e_invoicing.api.fbr_queue import FAILED as NEEDS_PERSON
from fbr_e_invoicing.api.fbr_queue import get_pause
from fbr_e_invoicing.api.fbr_setup import get_reporting_start, get_scenarios, get_setup_steps
from fbr_e_invoicing.api.fbr_status import (
    ERROR,
    INVALID,
    NOTHING_TO_REPORT,
    SUPPORTED_DOCTYPES,
    get_sandbox_flag,
)
from fbr_e_invoicing.api.permissions import check_app_permission
from fbr_e_invoicing.utils import (
    SETTINGS,
    get_company_field,
    get_configuration_error,
    get_enabled_companies,
    get_mode,
    get_setting,
    is_fbr_enabled,
    is_production,
    resolve_company,
)

# Why FBR does not have an invoice, the most urgent first.
UNCONFIRMED, REJECTED, FAILED, NOT_REPORTED, WAITING = STATES = (
    "unconfirmed",
    "rejected",
    "failed",
    "not_reported",
    "waiting",
)
MAX_OPEN = 5000
MAX_LISTED = 100
# Today and the 30 days before it: a number of columns at which the labels of the chart fit.
TREND_DAYS = 31
CERTIFICATE_NOTICE_DAYS = 30


# ============================================================
# INVOICES THAT FBR DOES NOT HAVE
# ============================================================


def get_open_invoices(company):
    """Submitted invoices that FBR should have but does not, the most urgent first."""
    queue = {
        (row.document_type, row.document_name): row
        for row in frappe.get_all(
            "FBR Queue",
            filters={"company": company},
            fields=["document_type", "document_name", "status", "failure_type", "error_message"],
        )
    }
    rows = []
    for doctype in SUPPORTED_DOCTYPES:
        if not frappe.has_permission(doctype, "read"):
            continue
        filters = {
            "company": company,
            "docstatus": 1,
            "is_opening": ["!=", "Yes"],
            "custom_submit_to_fbr": 1,
            "posting_date": [">=", get_reporting_start(company)],
            "custom_fbr_status": ["not in", NOTHING_TO_REPORT],
        }
        if doctype == "Sales Invoice":
            # Their POS Invoices are reported one by one.
            filters["is_consolidated"] = 0
        if get_company_field(company, RETURN_POSTING_FIELD) not in RETURN_NOTE_TYPES:
            filters["is_return"] = 0
        not_reported = {"custom_fbr_invoice_number": ["is", "not set"]}
        if is_production(company):
            not_reported["custom_fbr_sandbox"] = 1
        for row in frappe.get_list(
            doctype,
            filters=filters,
            or_filters=not_reported,
            fields=["name", "custom_fbr_status"],
            order_by="posting_date asc, creation asc",
            limit=MAX_OPEN,
        ):
            item = queue.get((doctype, row.name))
            rows.append(
                frappe._dict(
                    doctype=doctype,
                    name=row.name,
                    state=_get_state(row.custom_fbr_status, item),
                    message=cstr(item.error_message) if item else "",
                )
            )
    return sorted(rows, key=lambda row: STATES.index(row.state))


def _get_state(fbr_status, queue_item):
    if queue_item:
        if queue_item.failure_type == NO_ANSWER:
            return UNCONFIRMED
        return FAILED if queue_item.status == NEEDS_PERSON else WAITING
    return {INVALID: REJECTED, ERROR: FAILED}.get(fbr_status, NOT_REPORTED)


def get_open_counts(company, invoices=None):
    counts = dict.fromkeys(STATES, 0)
    for row in get_open_invoices(company) if invoices is None else invoices:
        counts[row.state] += 1
    return counts


def get_attention_list(company, limit=MAX_LISTED, invoices=None):
    """The most urgent invoices with their customer, value and what is wrong."""
    rows = (get_open_invoices(company) if invoices is None else invoices)[:limit]
    details = {}
    for doctype in SUPPORTED_DOCTYPES:
        if names := [row.name for row in rows if row.doctype == doctype]:
            for row in frappe.get_all(
                doctype,
                filters={"name": ["in", names]},
                fields=["name", "customer_name", "posting_date", "base_grand_total", "custom_fbr_response"],
            ):
                details[(doctype, row.name)] = row
    for row in rows:
        found = details.get((row.doctype, row.name)) or frappe._dict()
        response = found.pop("custom_fbr_response", "")
        row.update(found)
        if row.state in (REJECTED, FAILED) and not row.message:
            row.message = as_text(get_messages(cstr(response)))
        elif row.state == NOT_REPORTED:
            row.message = get_not_reportable_reason(frappe.get_doc(row.doctype, row.name))
    return rows


# ============================================================
# DASHBOARD
# ============================================================


@frappe.whitelist()
def get_dashboard(company: str | None = None):
    """Everything on the FBR Dashboard. Without a Company, the user's own one."""
    companies = [
        name for name in get_enabled_companies() if frappe.has_permission("Company", "read", doc=name)
    ]
    own = frappe.defaults.get_user_default("Company") or resolve_company()
    company = company or (own if own in companies else next(iter(companies), own))
    if not company:
        return {"companies": []}
    frappe.has_permission("Company", "read", doc=company, throw=True)

    invoices = get_open_invoices(company)
    status = _get_status(company, invoices)
    production = status["production"]
    return {
        **status,
        "company": company,
        "companies": companies,
        "currency": frappe.get_cached_value("Company", company, "default_currency"),
        "invoices": get_attention_list(company, invoices=invoices),
        "month": get_month(company),
        "trend": get_trend(company, invoices),
        "allowance": get_correction_allowance(company) if production else None,
        "scenarios": [] if production else get_scenarios(company),
        "closing": _get_last_closing(company) if production else None,
    }


@frappe.whitelist()
def get_company_status(company: str):
    """The short version, for the FBR tab of the Company."""
    frappe.has_permission("Company", "read", doc=company, throw=True)
    return {
        **_get_status(company, get_open_invoices(company) if is_fbr_enabled(company) else []),
        "may_open_dashboard": check_app_permission(),
    }


def get_hidden_doctypes():
    """The kinds of invoices that the user may not read. No number here includes them."""
    return [doctype for doctype in SUPPORTED_DOCTYPES if not frappe.has_permission(doctype, "read")]


def may_read_invoices():
    return len(get_hidden_doctypes()) < len(SUPPORTED_DOCTYPES)


def _get_status(company, invoices):
    enabled = is_fbr_enabled(company)
    return {
        "enabled": enabled,
        "may_read_invoices": may_read_invoices(),
        "sees_all_invoices": not get_hidden_doctypes(),
        "production": is_production(company),
        "mode": get_mode(company),
        "since": get_reporting_start(company),
        "counts": get_open_counts(company, invoices),
        "notices": get_notices(company) if enabled else [],
        "steps": get_setup_steps(company) if frappe.has_permission("Company", "write", doc=company) else [],
    }


def _get_reported(doctype, company, from_date, fields, **options):
    if not frappe.has_permission(doctype, "read"):
        return []
    return frappe.get_list(
        doctype,
        filters={
            "company": company,
            "docstatus": 1,
            "posting_date": [">=", from_date],
            "custom_fbr_invoice_number": ["is", "set"],
            "custom_fbr_sandbox": get_sandbox_flag(company),
        },
        fields=fields,
        **options,
    )


def get_month(company):
    """What FBR accepted this month, in company currency."""
    month = frappe._dict(from_date=get_first_day(nowdate()), invoices=0, value=0.0, tax=0.0)
    for doctype in SUPPORTED_DOCTYPES:
        for row in _get_reported(
            doctype,
            company,
            month.from_date,
            [
                {"COUNT": "name", "as": "invoices"},
                {"SUM": "base_net_total", "as": "value"},
                {"SUM": "base_total_taxes_and_charges", "as": "tax"},
            ],
            order_by=None,
        ):
            month.invoices += cint(row.invoices)
            month.value += flt(row.value)
            month.tax += flt(row.tax)
    return month


def get_trend(company, invoices=None):
    """Invoices per day: accepted by FBR, and still missing there."""
    from_date = getdate(add_days(nowdate(), 1 - TREND_DAYS))
    accepted, missing = defaultdict(int), defaultdict(int)
    for doctype in SUPPORTED_DOCTYPES:
        for row in _get_reported(
            doctype,
            company,
            from_date,
            ["posting_date", {"COUNT": "name", "as": "invoices"}],
            group_by="posting_date",
            order_by="posting_date",
        ):
            accepted[getdate(row.posting_date)] += cint(row.invoices)
    open_invoices = defaultdict(list)
    for row in get_open_invoices(company) if invoices is None else invoices:
        open_invoices[row.doctype].append(row.name)
    for doctype, names in open_invoices.items():
        for row in frappe.get_all(
            doctype,
            filters={"name": ["in", names], "posting_date": [">=", from_date]},
            fields=["posting_date", {"COUNT": "name", "as": "invoices"}],
            group_by="posting_date",
            order_by="posting_date",
        ):
            missing[getdate(row.posting_date)] += cint(row.invoices)
    dates = [getdate(add_days(from_date, day)) for day in range(TREND_DAYS)]
    return {
        "dates": [cstr(date) for date in dates],
        "accepted": [accepted[date] for date in dates],
        "missing": [missing[date] for date in dates],
    }


def get_notices(company):
    """[{color, text, route}]: what else needs somebody's attention. The route may be empty."""
    notices = []

    def add(color, text, *route):
        notices.append({"color": color, "text": text, "route": list(route)})

    # Who may read neither of them is not told anything about invoices.
    for doctype in get_hidden_doctypes() if may_read_invoices() else ():
        add("orange", _("{0} is left out here: your roles do not let you read it.").format(_(doctype)))

    form = ("Form", "Company", company)
    if error := get_configuration_error(company):
        add("red", error, *form)
    if is_scheduler_inactive(verbose=False):
        may_open = frappe.has_permission("System Settings", "read")
        add(
            "red",
            _("The scheduler of this site is off: nothing is sent again and no failure is noticed."),
            *(("Form", "System Settings") if may_open else ()),
        )
    if pause := get_pause(company):
        add(
            "orange",
            _("Sending is paused and tried again in a few minutes. {0}").format(pause),
            "List",
            "FBR Queue",
        )

    for doctype in SUPPORTED_DOCTYPES if is_production(company) else ():
        if not frappe.has_permission(doctype, "read"):
            continue
        filters = {**CANCELLED_ONLY_HERE, "company": company}
        fields = [{"COUNT": "name", "as": "invoices"}]
        [found] = frappe.get_list(doctype, filters=filters, fields=fields, order_by=None)
        if found.invoices:
            add(
                "orange",
                _(
                    "{0}: {1} cancelled in ERPNext, but still valid at FBR. Cancel them in FBR's portal "
                    "too, then use FBR > Record FBR Correction on each."
                ).format(_(doctype), found.invoices),
                "List",
                doctype,
                filters,
            )

    valid_until = get_company_field(company, "custom_fbr_certificate_valid_until")
    if valid_until and getdate(valid_until) < getdate(nowdate()):
        add(
            "red",
            _("The signing certificate expired on {0}. Invoices are reported without a signature.").format(
                formatdate(valid_until)
            ),
            *form,
        )
    elif valid_until and getdate(valid_until) <= getdate(add_days(nowdate(), CERTIFICATE_NOTICE_DAYS)):
        add("orange", _("The signing certificate expires on {0}.").format(formatdate(valid_until)), *form)

    if get_setting("master_data_status") == "Failed":
        message = get_setting("master_data_message")
        add("orange", _("FBR's lists could not be fetched: {0}").format(message), "Form", SETTINGS)

    if frappe.has_permission("FBR Incident", "read"):
        for row in frappe.get_list(
            "FBR Incident",
            filters={"company": company, "status": "Open"},
            fields=["name", "incident_type", "report_by"],
            order_by="report_by asc",
            limit=5,
        ):
            add(
                "red",
                _("{0}: decide on the report to FBR by {1}.").format(
                    _(row.incident_type), frappe.format(row.report_by, "Datetime")
                ),
                "Form",
                "FBR Incident",
                row.name,
            )
    return notices


def _get_last_closing(company):
    if not frappe.has_permission("FBR Closing", "read"):
        return None
    rows = frappe.get_list(
        "FBR Closing",
        filters={"company": company, "docstatus": 1, "period_type": "Day"},
        fields=["name", "from_date", "result"],
        order_by="from_date desc",
        limit=1,
    )
    return rows[0] if rows else None


# ============================================================
# NUMBER CARDS
# ============================================================


def get_card_company():
    """The Company of the number cards and the chart on the workspace."""
    company = frappe.defaults.get_user_default("Company") or resolve_company()
    companies = get_enabled_companies()
    if company not in companies:
        company = next(iter(companies), None)
    return company if company and frappe.has_permission("Company", "read", doc=company) else None


def _get_card(count, *route):
    if not may_read_invoices():
        # The desk shows a text as it is. A zero would say that everything is fine.
        return _("N/A")
    company = get_card_company()
    return {"value": count(company) if company else 0, "fieldtype": "Int", "route": list(route)}


def _count(company, *states):
    counts = get_open_counts(company)
    return sum(counts[state] for state in states)


@frappe.whitelist()
def get_attention_card(filters: dict | str | None = None):
    return _get_card(
        lambda company: _count(company, UNCONFIRMED, REJECTED, FAILED, NOT_REPORTED), "fbr-dashboard"
    )


@frappe.whitelist()
def get_waiting_card(filters: dict | str | None = None):
    return _get_card(lambda company: _count(company, WAITING), "fbr-dashboard")


@frappe.whitelist()
def get_accepted_card(filters: dict | str | None = None):
    return _get_card(lambda company: get_month(company).invoices, "query-report", "FBR Invoice Status")
