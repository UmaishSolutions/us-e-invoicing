"""When something is due at the tax offices, and reminding people of it.

The dates are those of the law: rule 18 of the Sales Tax Rules, rule 43 of the Income Tax Rules, and
the sections 118, 147 and 165 of the Income Tax Ordinance. FBR moves one now and then, so each
Tax Deadline has a date that people can change.
"""

from collections import defaultdict
from urllib.parse import quote

import frappe
from frappe import _
from frappe.utils import (
    add_days,
    cint,
    cstr,
    date_diff,
    escape_html,
    flt,
    fmt_money,
    formatdate,
    get_first_day,
    get_last_day,
    get_url,
    getdate,
)

from fbr_e_invoicing.api.fbr_alerts import tell_staff
from fbr_e_invoicing.api.fbr_withholding import Deposits, get_due_date, get_entries, get_statement_date
from fbr_e_invoicing.utils import get_company_field

DEADLINE = "Tax Deadline"
OPEN, DONE, NOT_NEEDED = "Open", "Done", "Not Needed"
COMPANY, AOP, INDIVIDUAL = "Company", "AOP", "Individual"

TRACK_FIELD = "custom_fbr_track_deadlines"
REMIND_FIELD = "custom_fbr_remind_before"
KIND_FIELD = "custom_fbr_taxpayer_kind"
YEAR_END_FIELD = "custom_fbr_tax_year_end"
SALES_TAX_FIELD = "custom_fbr_deadline_sales_tax"
PROVINCIAL_FIELD = "custom_fbr_deadline_provincial"
WITHHOLDING_FIELD = "custom_fbr_deadline_withholding"
INCOME_TAX_FIELD = "custom_fbr_deadline_income_tax"

SALES_DATA = "Sales Data (Annexes C and I)"
SALES_TAX_PAYMENT = "Sales Tax Payment"
SALES_TAX_RETURN = "Sales Tax Return"
PROVINCIAL_PAYMENT = "Provincial Sales Tax Payment"
PROVINCIAL_RETURN = "Provincial Sales Tax Return"
WITHHOLDING_STATEMENT = "Withholding Statement"
ADVANCE_TAX = "Advance Income Tax"
INCOME_TAX_RETURN = "Income Tax Return"
# What the settings of the Company switch on.
OBLIGATIONS = {
    SALES_DATA: SALES_TAX_FIELD,
    SALES_TAX_PAYMENT: SALES_TAX_FIELD,
    SALES_TAX_RETURN: SALES_TAX_FIELD,
    PROVINCIAL_PAYMENT: PROVINCIAL_FIELD,
    PROVINCIAL_RETURN: PROVINCIAL_FIELD,
    WITHHOLDING_STATEMENT: WITHHOLDING_FIELD,
    ADVANCE_TAX: INCOME_TAX_FIELD,
    INCOME_TAX_RETURN: INCOME_TAX_FIELD,
}
SETTINGS_FIELDS = (TRACK_FIELD, KIND_FIELD, YEAR_END_FIELD, *dict.fromkeys(OBLIGATIONS.values()))
DATA_DAY, PAYMENT_DAY, RETURN_DAY = 10, 15, 18
MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
DAYS_AHEAD = 92
# What was withheld longer ago is listed as one sum.
WEEKS_BACK = 5
MAX_SHOWN = 6


# ============================================================
# DATES
# ============================================================


def get_period(obligation, month_end, kind=COMPANY, year_end=6):
    """(from, to, due) of what is due for the period that ends in this month, if one does."""
    if obligation == SALES_DATA:
        return get_first_day(month_end), month_end, getdate(add_days(month_end, DATA_DAY))
    if obligation in (SALES_TAX_PAYMENT, PROVINCIAL_PAYMENT):
        return get_first_day(month_end), month_end, getdate(add_days(month_end, PAYMENT_DAY))
    if obligation in (SALES_TAX_RETURN, PROVINCIAL_RETURN):
        return get_first_day(month_end), month_end, getdate(add_days(month_end, RETURN_DAY))
    if obligation == INCOME_TAX_RETURN:
        if month_end.month != year_end:
            return None
        return get_first_day(month_end, 0, -11), month_end, _get_return_date(month_end, kind)
    if month_end.month % 3:
        return None
    from_date = get_first_day(month_end, 0, -2)
    if obligation == WITHHOLDING_STATEMENT:
        return from_date, month_end, get_statement_date(month_end)
    # Advance tax is due before the quarter is over.
    day = 15 if kind == INDIVIDUAL or month_end.month == 6 else 25
    return from_date, month_end, month_end.replace(day=day)


def _get_return_date(year_end, kind):
    """Section 118: companies whose tax year ends from January to June have until December."""
    if kind == COMPANY and year_end.month <= 6:
        return year_end.replace(month=12, day=31)
    due = year_end.replace(month=9, day=30)
    return due if due > year_end else due.replace(year=due.year + 1)


def get_deadlines(company, from_date, to_date):
    """[{obligation, from_date, to_date, due_date}] due between these dates. `company` is the document."""
    from_date, to_date = getdate(from_date), getdate(to_date)
    kind = company.get(KIND_FIELD) or COMPANY
    year_end = MONTHS.index(company.get(YEAR_END_FIELD) or "June") + 1
    deadlines = []
    # A return can be due a year after its period, and advance tax before the end of its own.
    month_end = getdate(get_last_day(get_first_day(from_date, 0, -13)))
    while month_end <= get_last_day(to_date):
        for obligation, field in OBLIGATIONS.items():
            period = cint(company.get(field)) and get_period(obligation, month_end, kind, year_end)
            if period and from_date <= period[2] <= to_date:
                deadlines.append(
                    frappe._dict(
                        obligation=obligation,
                        from_date=getdate(period[0]),
                        to_date=month_end,
                        due_date=period[2],
                    )
                )
        month_end = getdate(get_last_day(add_days(month_end, 1)))
    return sorted(deadlines, key=lambda row: row.due_date)


def get_title(obligation, from_date, to_date):
    if not (from_date and to_date):
        return _(obligation)
    from_date, to_date = getdate(from_date), getdate(to_date)
    if obligation == INCOME_TAX_RETURN:
        # A year that ends after June belongs to the next one.
        period = _("Tax Year {0}").format(to_date.year + (to_date.month > 6))
    elif (from_date.year, from_date.month) == (to_date.year, to_date.month):
        period = formatdate(to_date, "MMMM yyyy")
    else:
        first = formatdate(from_date, "MMMM" if from_date.year == to_date.year else "MMMM yyyy")
        period = _("{0} to {1}").format(first, formatdate(to_date, "MMMM yyyy"))
    return f"{_(obligation)}, {period}"


# ============================================================
# KEEPING THE LIST
# ============================================================


def create_all_deadlines():
    """Every night: what has come nearer."""
    for company in frappe.get_all("Company", filters={TRACK_FIELD: 1}, pluck="name"):
        try:
            create_deadlines(frappe.get_doc("Company", company))
            # One Company that fails must not take back the deadlines of another.
            frappe.db.commit()  # nosemgrep
        except Exception:
            frappe.db.rollback()
            frappe.log_error(title=f"Tax deadlines of {company}", message=frappe.get_traceback())


def create_deadlines(company):
    """Those of the next three months that are not there yet. What is over already is left out."""
    today = getdate()
    wanted = get_deadlines(company, today, add_days(today, DAYS_AHEAD))
    known = _get_known(company.name)
    for row in wanted:
        if (row.obligation, row.to_date) not in known:
            frappe.get_doc({"doctype": DEADLINE, "company": company.name, **row}).insert(
                ignore_permissions=True
            )


def _get_known(company):
    rows = frappe.get_all(DEADLINE, filters={"company": company}, fields=["obligation", "to_date"])
    return {(row.obligation, row.to_date) for row in rows}


def follow_settings(doc, method=None):
    """`on_update` of Company: the list follows what is ticked there."""
    before = doc.get_doc_before_save()
    was_tracked = before and cint(before.get(TRACK_FIELD))
    is_tracked = cint(doc.get(TRACK_FIELD))
    if not (was_tracked or is_tracked):
        return
    if was_tracked and is_tracked and not any(doc.has_value_changed(field) for field in SETTINGS_FIELDS):
        return
    today = getdate()
    wanted = {}
    if is_tracked:
        for row in get_deadlines(doc, today, add_days(today, DAYS_AHEAD)):
            wanted[row.obligation, row.to_date] = row.due_date
    for row in frappe.get_all(
        DEADLINE,
        filters={
            "company": doc.name,
            "status": OPEN,
            "obligation": ["in", list(OBLIGATIONS)],
            "due_date": [">=", today],
        },
        fields=["name", "obligation", "to_date", "due_date", "first_due_date", "remarks", "attachment"],
    ):
        # What somebody has worked on stays.
        is_touched = row.due_date != row.first_due_date or row.remarks or row.attachment
        if not is_touched and wanted.get((row.obligation, row.to_date)) != row.due_date:
            frappe.delete_doc(DEADLINE, row.name, ignore_permissions=True, delete_permanently=True)
    if is_tracked:
        create_deadlines(doc)


def mark_done(company, obligation, to_date, **values):
    """What is entered elsewhere, such as on the return itself, need not be entered here again."""
    filters = {"company": company, "obligation": obligation, "to_date": to_date, "status": OPEN}
    if name := frappe.db.get_value(DEADLINE, filters):
        doc = frappe.get_doc(DEADLINE, name)
        doc.update({"status": DONE, **values})
        doc.save(ignore_permissions=True)


# ============================================================
# WITHHELD INCOME TAX
# ============================================================


def get_undeposited(company):
    """[{from_date, to_date, due_date, amount}]: the weeks whose withheld income tax was not deposited.
    Older ones of the tax year are summed up. Until October, those of the last year are among them."""
    today = getdate()
    first_week = getdate(add_days(today, -today.weekday() - 7 * WEEKS_BACK))
    before = getdate(add_days(today, -DAYS_AHEAD))
    from_date = getdate(f"{before.year - (before.month < 7)}-07-01")
    entries = get_entries(company, from_date, today)
    if not entries:
        return []
    deposits = Deposits(company, from_date, today)
    weeks = defaultdict(float)
    for entry in entries:
        weeks[get_due_date(entry.withholding_date)] += deposits.get_open(entry)
    rows = [
        frappe._dict(
            from_date=getdate(add_days(due_date, -13)),
            to_date=getdate(add_days(due_date, -7)),
            due_date=getdate(due_date),
            amount=flt(amount, 2),
        )
        for due_date, amount in sorted(weeks.items())
        if amount >= Deposits.TOLERANCE
    ]
    older = [row for row in rows if row.from_date < first_week]
    if len(older) < 2:
        return rows
    total = frappe._dict(older[0], to_date=older[-1].to_date, amount=flt(sum(row.amount for row in older), 2))
    return [total, *rows[len(older) :]]


# ============================================================
# REMINDERS
# ============================================================


def remind():
    """Every morning, for each Company where something is due soon, today, or since yesterday."""
    for company in frappe.get_all("Company", filters={TRACK_FIELD: 1}, pluck="name"):
        try:
            _remind(company)
            frappe.db.commit()  # nosemgrep
        except Exception:
            frappe.db.rollback()
            frappe.log_error(title=f"Tax deadlines of {company}", message=frappe.get_traceback())


def _remind(company):
    days_before = max(cint(get_company_field(company, REMIND_FIELD)), 0)
    rows = [row for row in _get_open(company) if row.days <= days_before]
    # Once before, on the day, on the day after, and then every week until it is done.
    if not any(row.days in (days_before, 0) or (row.days < 0 and -row.days % 7 == 1) for row in rows):
        return
    lines = [f"{row.title}: {_describe(row)}" for row in rows]
    is_late = any(row.days < 0 for row in rows)
    first = next((row for row in rows if row.name), None)
    address = get_url(f"/desk/tax-deadline?company={quote(company)}&status=Open")
    tell_staff(
        company,
        (_("Tax deadlines of {0} have passed") if is_late else _("Tax deadlines of {0}")).format(company),
        lines,
        DEADLINE if first else "Company",
        first.name if first else company,
        details=f'<a href="{escape_html(address)}">{_("Open the Tax Deadlines")}</a>',
    )


def _describe(row):
    date = formatdate(row.due_date)
    if row.days < 0:
        return _("was due on {0}").format(date)
    return _("due today") if row.days == 0 else _("due on {0}").format(date)


def _get_open(company, ignore_permissions=True, limit=None):
    """What is to be done, the most urgent first: {title, due_date, days, name or route}"""
    today = getdate()
    rows = (frappe.get_all if ignore_permissions else frappe.get_list)(
        DEADLINE,
        filters={"company": company, "status": OPEN},
        fields=["name", "title", "due_date"],
        order_by="due_date, creation",
        limit=limit,
    )
    if cint(get_company_field(company, WITHHOLDING_FIELD)) and (
        ignore_permissions or frappe.has_permission("FBR Tax Deposit", "read")
    ):
        currency = frappe.get_cached_value("Company", company, "default_currency")
        for week in get_undeposited(company):
            period = {
                "company": company,
                "from_date": cstr(week.from_date),
                "to_date": cstr(week.to_date),
            }
            rows.append(
                frappe._dict(
                    title=_("Deposit {0} of withheld income tax").format(
                        fmt_money(week.amount, currency=currency)
                    ),
                    due_date=week.due_date,
                    route=["query-report", "FBR Withholding Statement", period],
                )
            )
    for row in rows:
        row.days = date_diff(row.due_date, today)
    return sorted(rows, key=lambda row: row.due_date)[:limit]


# ============================================================
# SCREENS
# ============================================================


def get_panel(company):
    """What is due next, for the FBR Dashboard: {tracked, rows}. None if it does not concern the user."""
    if not frappe.has_permission(DEADLINE, "read"):
        return None
    if not cint(get_company_field(company, TRACK_FIELD)):
        may_turn_on = frappe.has_permission("Company", "write", doc=company)
        return {"tracked": False, "rows": []} if may_turn_on else None
    return {"tracked": True, "rows": _get_open(company, ignore_permissions=False, limit=MAX_SHOWN)}


@frappe.whitelist()
def get_events(
    doctype: str,
    start: str,
    end: str,
    field_map: str | dict | None = None,
    filters: str | list | dict | None = None,
    fields: str | list | None = None,
    order_by: str | None = None,
):
    """For the calendar. Frappe's own method leaves out the status, which gives the color."""
    frappe.has_permission(DEADLINE, "read", throw=True)
    filters = [
        *(frappe.parse_json(filters) or []),
        [DEADLINE, "due_date", "between", [getdate(start), getdate(end)]],
    ]
    return frappe.get_list(
        DEADLINE,
        filters=filters,
        fields=["name", "title", "due_date", "status"],
        order_by="due_date, creation",
        limit=0,
    )
