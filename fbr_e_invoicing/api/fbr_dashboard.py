"""What the FBR Dashboard, the number cards and the daily summary show.

Everything is read as the current user, so nobody sees more here than in the lists.
"""

from collections import defaultdict

import frappe
from frappe import _
from frappe.email.doctype.email_account.email_account import EmailAccount
from frappe.utils import (
    add_days,
    add_to_date,
    cint,
    create_batch,
    cstr,
    flt,
    fmt_money,
    formatdate,
    get_first_day,
    get_last_day,
    getdate,
    now_datetime,
    nowdate,
)
from frappe.utils.scheduler import is_scheduler_inactive

from fbr_e_invoicing.api.build_fbr_payload import (
    RETURN_NOTE_TYPES,
    RETURN_POSTING_FIELD,
    get_not_reportable_reason,
)
from fbr_e_invoicing.api.fbr_client import UNCONFIRMED as NO_ANSWER
from fbr_e_invoicing.api.fbr_closing import DAY, get_amounts, get_due_closings
from fbr_e_invoicing.api.fbr_correction import (
    CANCELLED_ONLY_HERE,
    get_correction_allowance,
    may_see_allowance,
)
from fbr_e_invoicing.api.fbr_customs import (
    DECLARATION,
    get_undeclared_exports,
    get_undeclared_imports,
)
from fbr_e_invoicing.api.fbr_deadlines import get_panel
from fbr_e_invoicing.api.fbr_errors import as_text, get_messages
from fbr_e_invoicing.api.fbr_purchase import get_purchases
from fbr_e_invoicing.api.fbr_queue import FAILED as NEEDS_PERSON
from fbr_e_invoicing.api.fbr_queue import get_pause
from fbr_e_invoicing.api.fbr_scenarios import get_overview
from fbr_e_invoicing.api.fbr_setup import get_reporting_start, get_setup_steps
from fbr_e_invoicing.api.fbr_status import (
    ERROR,
    INVALID,
    NOTHING_TO_REPORT,
    SUPPORTED_DOCTYPES,
    VALID,
    get_sandbox_flag,
)
from fbr_e_invoicing.api.fbr_stock_transfer import NOTE, get_moved_goods
from fbr_e_invoicing.api.fbr_withheld_sales_tax import is_used
from fbr_e_invoicing.api.permissions import check_app_permission
from fbr_e_invoicing.utils import (
    SETTINGS,
    get_company_field,
    get_configuration_error,
    get_enabled_companies,
    get_integrator,
    get_mode,
    get_setting,
    is_copy,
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
RETURN = "FBR Sales Tax Return"
MAX_OPEN = 5000
MAX_LISTED = 100
BATCH_SIZE = 1000
# Today and the 30 days before it: a number of columns at which the labels of the chart fit.
TREND_DAYS = 31
CERTIFICATE_NOTICE_DAYS = LICENSE_NOTICE_DAYS = 30
WORKER_NOTICE_MINUTES = 60
TRANSFER_NOTICE_DAYS = 7


# ============================================================
# INVOICES THAT FBR DOES NOT HAVE
# ============================================================


def get_open_invoices(company, from_date=None, to_date=None, ignore_permissions=False):
    """Submitted invoices that FBR should have but does not, the most urgent first."""
    from_date = max(getdate(from_date or get_reporting_start(company)), getdate(get_reporting_start(company)))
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
        if not (ignore_permissions or frappe.has_permission(doctype, "read")):
            continue
        filters = {
            "company": company,
            "docstatus": 1,
            "is_opening": ["!=", "Yes"],
            "custom_submit_to_fbr": 1,
            "posting_date": ["between", [from_date, to_date]] if to_date else [">=", from_date],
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
            fields=["name", "posting_date", "custom_fbr_status"],
            order_by="posting_date asc, creation asc",
            # All of a period are needed. Without an end it is about what to do next.
            limit=None if to_date else MAX_OPEN,
            ignore_permissions=ignore_permissions,
        ):
            item = queue.get((doctype, row.name))
            rows.append(
                frappe._dict(
                    doctype=doctype,
                    name=row.name,
                    posting_date=row.posting_date,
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
    """The most urgent invoices with their customer, value and what is wrong.

    The dashboard also shows them by state, so each state gets its share.
    """
    rows, per_state = [], defaultdict(int)
    for row in get_open_invoices(company) if invoices is None else invoices:
        per_state[row.state] += 1
        if per_state[row.state] <= limit:
            rows.append(row)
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
    if not check_app_permission():
        frappe.throw(_("Your roles do not let you open the FBR Dashboard."), frappe.PermissionError)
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
        "allowance": get_correction_allowance(company) if production and may_see_allowance() else None,
        "scenarios": get_overview(company) if status["enabled"] and not production else None,
        "closing": _get_last_closing(company) if production else None,
        "tax_return": get_return_checks(company) if production else None,
        "deadlines": get_panel(company),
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


def _get_late_notices(company, invoices):
    """Rule 150XC: what was issued without FBR is uploaded within 24 hours."""
    # The day before yesterday is over by more than that, whatever the time was.
    limit = getdate(add_days(nowdate(), -1))
    late = [row for row in invoices if getdate(row.posting_date) < limit]
    if not late or not is_production(company):
        return []
    first = min(getdate(row.posting_date) for row in late)
    return [
        {
            "color": "red",
            "text": _(
                "{0} invoices are older than 24 hours and not at FBR. FBR wants them within 24 hours after "
                "the connection is back."
            ).format(len(late))
            if len(late) > 1
            else _(
                "1 invoice is older than 24 hours and not at FBR. FBR wants it within 24 hours after the "
                "connection is back."
            ),
            "route": [
                "query-report",
                "FBR Invoice Status",
                {"company": company, "from_date": cstr(first), "to_date": nowdate(), "only_missing": 1},
            ],
        }
    ]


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
        "notices": [*_get_late_notices(company, invoices), *get_notices(company)] if enabled else [],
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
        names = [row.name for row in _get_reported(doctype, company, month.from_date, ["name"])]
        month.invoices += len(names)
        for batch in create_batch(names, BATCH_SIZE):
            for amounts in get_amounts(doctype, frappe.qb.DocType(doctype).name.isin(batch)).values():
                value = amounts.pop("value")
                month.value += value
                month.tax += sum(amounts.values())
    return month


def count_accepted(company):
    return sum(
        cint(row.invoices)
        for doctype in SUPPORTED_DOCTYPES
        for row in _get_reported(
            doctype, company, get_first_day(nowdate()), [{"COUNT": "name", "as": "invoices"}], order_by=None
        )
    )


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
    for row in get_open_invoices(company) if invoices is None else invoices:
        missing[getdate(row.posting_date)] += 1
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
        may_confirm = False
        if is_copy() and frappe.has_permission(SETTINGS, "read"):
            may_confirm = True
        add("red", error, *(("Form", SETTINGS) if may_confirm else form))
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
            {"company": company},
        )
    elif not get_configuration_error(company) and (since := _get_neglected(company)):
        add(
            "red",
            _(
                "Invoices have been due since {0}, but nothing sends them. The background workers of this site "
                "may have stopped."
            ).format(frappe.format(since, "Datetime")),
            "List",
            "FBR Queue",
            {"company": company},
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

    if cint(get_company_field(company, "custom_fbr_email_invoices")) and not EmailAccount.find_outgoing(
        match_by_doctype="Sales Invoice"
    ):
        add("orange", _("Invoices cannot be emailed to customers: there is no outgoing Email Account."))

    integrator = get_integrator(company)
    ends_on = integrator and integrator.license_valid_until
    if ends_on and getdate(ends_on) <= getdate(add_days(nowdate(), LICENSE_NOTICE_DAYS)):
        is_over = getdate(ends_on) < getdate(nowdate())
        text = (
            _("The licence of {0} ended on {1}. You have 90 days to move to another licensed integrator.")
            if is_over
            else _("The licence of {0} ends on {1}. Ask whether FBR has renewed it.")
        )
        add(
            "red" if is_over else "orange",
            text.format(integrator.name, formatdate(ends_on)),
            "Form",
            integrator.doctype,
            integrator.name,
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

    if is_production(company) and frappe.has_permission("FBR Closing", "read"):
        if open_day := _get_day_left_open(company):
            add(
                "orange",
                _(
                    "The days since {0} are not closed. If that does not happen tonight either, look into the "
                    "Error Log."
                ).format(formatdate(open_day)),
                "List",
                "FBR Closing",
            )

    if frappe.has_permission(NOTE, "read"):
        period = {"from_date": add_days(nowdate(), -TRANSFER_NOTICE_DAYS), "to_date": nowdate()}
        count, _unknown = get_moved_goods(company, *period.values(), count_only=True)
        if count:
            add(
                "orange",
                _(
                    "Goods went to another address without a Stock Transfer Note in the last {0} days: {1}."
                ).format(TRANSFER_NOTICE_DAYS, count),
                "query-report",
                "FBR Stock Transfer Register",
                {"company": company, **period, "only_to_check": 1},
            )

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


def _get_day_left_open(company):
    """The first day that should have been closed the night before the last one, or earlier."""
    if not frappe.db.exists("FBR Closing", {"company": company, "docstatus": 1}):
        return None
    days = [date for period_type, date in get_due_closings(company) if period_type == DAY]
    return days[0] if days and days[0] < getdate(add_days(nowdate(), -1)) else None


def _get_neglected(company):
    """Since when an invoice is due that no worker has taken. Every 5 minutes there should be one."""
    since = frappe.db.get_value(
        "FBR Queue",
        {
            "company": company,
            "status": "Pending",
            "next_retry_at": ["<", add_to_date(now_datetime(), minutes=-WORKER_NOTICE_MINUTES)],
        },
        "next_retry_at",
        order_by="next_retry_at asc",
    )
    # One that has much to do is no problem.
    is_busy = since and frappe.db.exists(
        "FBR Logs",
        {
            "company": company,
            "submitted_at": [">", add_to_date(now_datetime(), minutes=-WORKER_NOTICE_MINUTES)],
        },
    )
    return None if is_busy else since


def get_return_checks(company):
    """What to look at before the sales tax return of last month is filed: {from_date, checks, withheld}"""
    from_date = get_first_day(add_days(get_first_day(nowdate()), -1))
    to_date = get_last_day(from_date)
    purchases = None
    if frappe.has_permission("Purchase Invoice", "read"):
        purchases = get_purchases(company, from_date, to_date)
    checks = get_month_checks(company, from_date, to_date, purchases)
    if check := _get_return_check(company, from_date):
        checks.append(check)
    withheld = flt(sum(row.sales_tax_withheld for row in purchases or []), 2)
    return {"from_date": cstr(from_date), "checks": checks, "withheld": withheld}


def _get_return_check(company, from_date):
    if not frappe.has_permission(RETURN, "read"):
        return None
    doc = frappe.db.get_value(
        RETURN,
        {"company": company, "from_date": from_date, "docstatus": ["<", 2]},
        ["name", "docstatus", "filed_on", "balance_payable", "currency"],
        as_dict=True,
    )
    if not doc:
        new = {"company": company, "from_date": cstr(from_date)}
        return {
            "text": _("Return not calculated yet"),
            "state": "missing",
            "route": ["Form", RETURN, "new", new],
        }
    route = ["Form", RETURN, doc.name]
    if doc.filed_on:
        return {
            "text": _("Return filed on {0}").format(formatdate(doc.filed_on)),
            "state": "done",
            "route": route,
        }
    amount = fmt_money(max(doc.balance_payable, 0), currency=doc.currency)
    text = _("Return not filed yet, {0} to pay") if doc.docstatus else _("Return is a draft, {0} to pay")
    return {"text": text.format(amount), "state": "open", "route": route}


def get_month_checks(company, from_date, to_date, purchases):
    """What to look at before a month is declared: [{text, state, route}]. `state` is "done", "open" or
    "missing". `purchases`: from `get_purchases`, or None if they do not concern the user."""
    period = {"company": company, "from_date": cstr(from_date), "to_date": cstr(to_date)}
    checks = []

    def add(text, state, *route):
        checks.append({"text": text, "state": state, "route": list(route)})

    if may_read_invoices() and getdate(get_reporting_start(company)) <= getdate(to_date):
        count = len(get_open_invoices(company, from_date, to_date))
        add(
            _("Sales that FBR does not have: {0}").format(count) if count else _("FBR has all sales"),
            "open" if count else "done",
            *("query-report", "FBR Invoice Status", {**period, "only_missing": cint(count > 0)}),
        )
    if frappe.has_permission("FBR Closing", "read"):
        closing = frappe.db.get_value(
            "FBR Closing",
            {"company": company, "docstatus": 1, "period_type": "Month", "from_date": from_date},
            ["name", "result"],
            as_dict=True,
        )
        if closing:
            balanced = closing.result == "Balanced"
            text = _("Monthly closing is balanced") if balanced else _("Monthly closing needs attention")
            add(text, "done" if balanced else "open", "Form", "FBR Closing", closing.name)
        else:
            add(_("Month not closed yet"), "missing", "List", "FBR Closing")
    if frappe.has_permission("FBR Comparison", "read"):
        for kind, matches, differs, not_done, entered_later in (
            (
                "Sales",
                _("Sales match FBR's list"),
                _("Sales differ from FBR's list: {0}"),
                _("Sales not compared with FBR's list yet"),
                _("Sales were entered after the comparison with FBR's list"),
            ),
            (
                "Purchases",
                _("Purchases match FBR's list"),
                _("Purchases differ from FBR's list: {0}"),
                _("Purchases not compared with FBR's list yet"),
                _("Purchases were entered after the comparison with FBR's list"),
            ),
        ):
            comparison = _get_comparison(company, kind, from_date, to_date)
            if not comparison:
                add(not_done, "missing", "List", "FBR Comparison", {"company": company, "compare": kind})
            elif _is_older_than_invoices(comparison, company, kind, from_date, to_date):
                add(entered_later, "open", "Form", "FBR Comparison", comparison.name)
            elif comparison.difference_count:
                text = differs.format(comparison.difference_count)
                add(text, "open", "Form", "FBR Comparison", comparison.name)
            else:
                add(matches, "done", "Form", "FBR Comparison", comparison.name)
    if purchases is not None:
        count = sum(bool(row.problems) for row in purchases)
        add(
            _("Purchases to check: {0}").format(count) if count else _("Nothing to check on purchases"),
            "open" if count else "done",
            *("query-report", "FBR Input Tax Report", {**period, "only_to_check": cint(count > 0)}),
        )
        not_withheld = sum(bool(row.not_withheld) for row in purchases)
        if not_withheld and not is_used(company):
            add(
                _(
                    "Bought from suppliers who are not active taxpayers, without withholding sales tax: {0}"
                ).format(not_withheld),
                "open",
                *("Form", "Company", company),
            )
    if frappe.has_permission(DECLARATION, "read"):
        for text, doctype, names in (
            (
                _("Imports without a Goods Declaration: {0}"),
                "Purchase Invoice",
                get_undeclared_imports(purchases or []),
            ),
            (
                _("Exports without a Goods Declaration: {0}"),
                "Sales Invoice",
                get_undeclared_exports(company, from_date, to_date),
            ),
        ):
            if names:
                # The address of a list has room for so many.
                shown = {"name": ["in", names[:MAX_LISTED]]}
                add(text.format(len(names)), "open", "List", doctype, shown)
    return checks


def _get_comparison(company, kind, from_date, to_date):
    """The last one that covers the whole month."""
    rows = frappe.get_all(
        "FBR Comparison",
        filters={
            "company": company,
            "compare": kind,
            "from_date": ["<=", from_date],
            "to_date": [">=", to_date],
        },
        fields=["name", "difference_count", "compared_on"],
        order_by="compared_on desc",
        limit=1,
    )
    return rows[0] if rows else None


def _is_older_than_invoices(comparison, company, kind, from_date, to_date):
    return any(
        frappe.db.exists(
            doctype,
            {
                "company": company,
                "docstatus": 1,
                "posting_date": ["between", [from_date, to_date]],
                "creation": [">", comparison.compared_on],
            },
        )
        for doctype in (SUPPORTED_DOCTYPES if kind == "Sales" else ("Purchase Invoice",))
    )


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


def _get_card(count, *route, **filters):
    if not may_read_invoices():
        # The desk shows a text as it is. A zero would say that everything is fine.
        return _("N/A")
    company = get_card_company()
    return {
        "value": count(company) if company else 0,
        "fieldtype": "Int",
        "route": list(route),
        "route_options": {"company": company, **filters},
    }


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
    return _get_card(
        count_accepted,
        "query-report",
        "FBR Invoice Status",
        from_date=cstr(get_first_day(nowdate())),
        to_date=nowdate(),
        fbr_status=VALID,
    )
