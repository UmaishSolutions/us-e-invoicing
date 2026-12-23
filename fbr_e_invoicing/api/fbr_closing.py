"""Closing of the day, week and month, rule 150R(4)(f) of the Sales Tax Rules.

The rule does not say what a closing contains. Here it sets the sales in ERPNext against
what FBR accepted, lists what is still open, and seals the records of the day: the seal
is a fingerprint of all of them and of the seal before it, so none can be changed or
removed later without showing.
"""

import hashlib
import json
from collections import defaultdict

import frappe
from frappe import _
from frappe.query_builder.functions import IfNull, Sum
from frappe.utils import (
    add_days,
    cint,
    cstr,
    flt,
    fmt_money,
    format_date,
    get_first_day,
    get_first_day_of_week,
    get_last_day,
    get_last_day_of_week,
    getdate,
    nowdate,
)

from fbr_e_invoicing.api.fbr_advance import get_advances_without_invoice
from fbr_e_invoicing.api.fbr_correction import CANCELLED, CANCELLED_ONLY_HERE
from fbr_e_invoicing.api.fbr_encryption import (
    UnreadableRecordError,
    decrypt_text,
    get_record_hash,
)
from fbr_e_invoicing.api.fbr_incident import INCONSISTENT_DATA, TAMPERING, record_incident
from fbr_e_invoicing.api.fbr_status import (
    ERROR,
    INVALID,
    NOT_POSTED,
    SUPPORTED_DOCTYPES,
    get_fbr_status,
    get_invoice_number,
)
from fbr_e_invoicing.api.fbr_tax import (
    EXTRA_TAX,
    FED,
    FURTHER_TAX,
    SALES_TAX,
    classify_tax_account,
)
from fbr_e_invoicing.utils import get_enabled_companies, is_live

DAY, WEEK, MONTH = "Day", "Week", "Month"
TAX_FIELDS = {
    SALES_TAX: "sales_tax",
    FURTHER_TAX: "further_tax",
    EXTRA_TAX: "extra_tax",
    FED: "fed",
}
PAYLOAD_TAX_FIELDS = ("salesTaxApplicable", "furtherTax", "extraTax", "fedPayable")
AMOUNT_FIELDS = ("value", *TAX_FIELDS.values())
# Rounding per invoice, plus a paisa per item.
TOLERANCE = 1.0
MAX_LISTED = 20
MAX_CATCH_UP_DAYS = 62


# ============================================================
# SCHEDULER
# ============================================================


def close_periods():
    """Every night: close yesterday, and the week or month that ended with it."""
    for company in get_enabled_companies():
        if not is_live(company):
            continue
        for period_type, date in get_due_closings(company):
            try:
                make_closing(company, period_type, date)
                # Every closing is complete in itself.
                frappe.db.commit()  # nosemgrep
            except Exception:
                frappe.db.rollback()
                frappe.log_error(
                    title=f"FBR Closing: {company}, {period_type} {date}",
                    message=frappe.get_traceback(),
                )
                # Closings build on each other. Tomorrow it starts here again.
                break


def get_due_closings(company):
    """[(period type, a date in it)] since the first closing, or yesterday if there is none."""
    yesterday = getdate(add_days(nowdate(), -1))
    done = {
        (row.period_type, getdate(row.from_date))
        for row in frappe.get_all(
            "FBR Closing",
            filters={"company": company, "docstatus": 1},
            fields=["period_type", "from_date"],
        )
    }
    date = max(
        min((start for period, start in done if period == DAY), default=yesterday),
        getdate(add_days(yesterday, 1 - MAX_CATCH_UP_DAYS)),
    )
    due = []
    while date <= yesterday:
        for period_type in (DAY, WEEK, MONTH):
            start, end = get_period(period_type, date)
            if date == end and (period_type, start) not in done:
                due.append((period_type, date))
        date = getdate(add_days(date, 1))
    return due


def make_closing(company, period_type, date):
    values = {"company": company, "period_type": period_type, "from_date": get_period(period_type, date)[0]}
    # Somebody may have started it by hand and left it as a draft.
    draft = frappe.db.get_value("FBR Closing", {**values, "docstatus": 0})
    doc = (
        frappe.get_doc("FBR Closing", draft)
        if draft
        else frappe.get_doc({"doctype": "FBR Closing", **values})
    )
    doc.flags.ignore_permissions = True
    doc.submit()
    return doc


def get_period(period_type, date):
    date = getdate(date)
    if period_type == WEEK:
        return getdate(get_first_day_of_week(date)), getdate(get_last_day_of_week(date))
    if period_type == MONTH:
        return getdate(get_first_day(date)), getdate(get_last_day(date))
    return date, date


# ============================================================
# WHAT A CLOSING CONTAINS
# ============================================================


def calculate_closing(doc):
    """Fill in an FBR Closing. Returns the problems that belong in the incident log, as
    [(incident type, date, text)]."""
    day_closings = {
        getdate(row.from_date): row
        for row in frappe.get_all(
            "FBR Closing",
            filters={
                "company": doc.company,
                "period_type": DAY,
                "docstatus": 1,
                "from_date": ["between", [doc.from_date, doc.to_date]],
            },
            fields=["name", "from_date", "invoice_count", "value", "tax"],
        )
    }
    doc.update(
        dict.fromkeys(
            ("invoice_count", "value", "tax", "accepted_count", "accepted_value", "accepted_tax"),
            0,
        )
    )
    first_closing = frappe.db.get_value(
        "FBR Closing",
        {"company": doc.company, "period_type": DAY, "docstatus": 1},
        "from_date",
        order_by="from_date",
    )
    groups, to_check, problems = {}, defaultdict(list), []
    changed, missing = [], []

    date = getdate(doc.from_date)
    while date <= getdate(doc.to_date):
        day = _get_day(doc.company, date)
        for key, row in day.groups.items():
            group = groups.setdefault(key, defaultdict(float))
            for fieldname, amount in row.items():
                group[fieldname] += amount
        for fieldname, amount in day.totals.items():
            doc.set(fieldname, flt(doc.get(fieldname) + amount, 2))
        for label, names in day.to_check.items():
            to_check[label].extend(names)
        problems.extend((INCONSISTENT_DATA, date, text) for text in day.problems)

        if doc.period_type != DAY:
            if not (closing := day_closings.get(date)):
                # Days from before the app was in use are not missing.
                if first_closing and date > getdate(first_closing):
                    missing.append(format_date(date))
            elif closing.invoice_count != day.totals["invoice_count"] or any(
                abs(flt(closing[fieldname]) - day.totals[fieldname]) > 0.01 for fieldname in ("value", "tax")
            ):
                changed.append(
                    _("{0}: {1} instead of {2}").format(
                        format_date(date),
                        fmt_money(day.totals["value"], currency=doc.currency),
                        fmt_money(closing.value, currency=doc.currency),
                    )
                )
        date = getdate(add_days(date, 1))

    doc.set("details", [])
    for (doctype, kind, fbr_status), row in sorted(groups.items()):
        doc.append(
            "details",
            {
                "document_type": doctype,
                "kind": kind,
                "fbr_status": fbr_status,
                "currency": doc.currency,
                "total": flt(sum(row[fieldname] for fieldname in AMOUNT_FIELDS), 2),
                **{fieldname: flt(row[fieldname], 2) for fieldname in AMOUNT_FIELDS},
                "invoice_count": cint(row["invoice_count"]),
            },
        )
    doc.accepted_count, doc.invoice_count = cint(doc.accepted_count), cint(doc.invoice_count)

    if doc.period_type == DAY:
        seal = make_day_seal(doc.company, doc.from_date, doc.previous_closing)
        problems.extend((TAMPERING, doc.from_date, text) for text in seal.problems)
        doc.record_count, doc.seal = seal.record_count, seal.seal
    else:
        problems.extend(
            (TAMPERING, row.from_date, text) for row in day_closings.values() for text in verify_day(row.name)
        )
        closings = frappe.get_all(
            "FBR Closing",
            filters={"name": ["in", [row.name for row in day_closings.values()] or [""]]},
            fields=["seal", "record_count"],
            order_by="from_date",
        )
        doc.record_count = sum(row.record_count for row in closings)
        doc.seal = _combine([row.seal for row in closings])

    lines = [_shorten(label, names) for label, names in to_check.items() if names]
    if missing:
        lines.append(_shorten(_("Days without a closing"), missing))
    if changed:
        lines.append(_shorten(_("Sales changed after the daily closing"), changed))
    lines.extend(text for _type, _date, text in problems)
    doc.to_check = "\n".join(lines)
    doc.result = "Needs Attention" if lines else "Balanced"
    return problems


def _shorten(label, names):
    text = ", ".join(cstr(name) for name in names[:MAX_LISTED])
    if len(names) > MAX_LISTED:
        text = _("{0} and {1} more").format(text, len(names) - MAX_LISTED)
    return f"{label} ({len(names)}): {text}"


def _get_day(company, date):
    day = frappe._dict(
        groups={},
        totals=defaultdict(float, invoice_count=0, value=0.0, tax=0.0),
        to_check=defaultdict(list),
        problems=[],
    )
    waiting, rejected = _("No FBR Invoice Number yet"), _("Rejected by FBR")
    signs = frappe.get_cached_value("Company", company, "custom_fbr_signing_certificate")

    for doctype in SUPPORTED_DOCTYPES:
        reported = _get_reported_amounts(doctype, company, date)
        for invoice in _get_invoices(doctype, company, date):
            tax = sum(invoice[fieldname] for fieldname in TAX_FIELDS.values())
            group = day.groups.setdefault((doctype, invoice.kind, invoice.fbr_status), defaultdict(float))
            group["invoice_count"] += 1
            for fieldname in AMOUNT_FIELDS:
                group[fieldname] += invoice[fieldname]
            day.totals["invoice_count"] += 1
            day.totals["value"] += invoice.value
            day.totals["tax"] += tax

            if not invoice.custom_fbr_invoice_number:
                if invoice.fbr_status == INVALID:
                    day.to_check[rejected].append(invoice.name)
                elif invoice.fbr_status in (NOT_POSTED, ERROR):
                    day.to_check[waiting].append(invoice.name)
                continue
            if invoice.custom_fbr_correction == CANCELLED:
                day.to_check[_("Cancelled at FBR but not in ERPNext")].append(invoice.name)
                continue

            log = reported.get(invoice.custom_fbr_invoice_number)
            if not log:
                day.problems.append(
                    _("{0}: FBR Logs has no record of {1}.").format(
                        invoice.name, invoice.custom_fbr_invoice_number
                    )
                )
                accepted = (invoice.value, tax)
            elif log.document_name != invoice.name or log.value is None:
                # Edited in FBR's portal and amended here, or unreadable (see the seal).
                accepted = (invoice.value, tax)
            else:
                sign = -1 if cint(invoice.is_return) else 1
                accepted = (log.value * sign, log.tax * sign)
                tolerance = TOLERANCE + 0.01 * log.item_count
                if abs(accepted[0] - invoice.value) > tolerance or abs(accepted[1] - tax) > tolerance:
                    day.problems.append(
                        _("{0}: FBR accepted a value of {1} and tax of {2}, ERPNext has {3} and {4}.").format(
                            invoice.name,
                            *(f"{flt(amount, 2):,.2f}" for amount in (*accepted, invoice.value, tax)),
                        )
                    )
                if signs and not log.signed:
                    day.to_check[_("Accepted by FBR but not signed")].append(invoice.name)
            day.totals["accepted_count"] += 1
            day.totals["accepted_value"] += accepted[0]
            day.totals["accepted_tax"] += accepted[1]

        day.to_check[_("Drafts")].extend(
            frappe.get_all(
                doctype,
                filters={"company": company, "posting_date": date, "docstatus": 0},
                pluck="name",
            )
        )
        for name in frappe.get_all(
            doctype,
            filters={**CANCELLED_ONLY_HERE, "company": company, "posting_date": date},
            pluck="name",
        ):
            day.problems.append(_("{0}: cancelled in ERPNext, but still valid at FBR.").format(name))

    day.to_check[_("Advance payments without an invoice")].extend(
        row.name for row in get_advances_without_invoice(company, date, date)
    )
    day.totals = {fieldname: flt(amount, 2) for fieldname, amount in day.totals.items()}
    return day


def _get_invoices(doctype, company, date):
    """Submitted invoices of a day with their value and the taxes FBR is told about.

    In company currency and negative for returns. What was already invoiced on advance
    receipt invoices is left out.
    """
    # Opening invoices are no sales of the day.
    filters = {
        "company": company,
        "posting_date": date,
        "docstatus": 1,
        "is_opening": ["!=", "Yes"],
    }
    fields = [
        "name",
        "company",
        "is_return",
        "custom_submit_to_fbr",
        "custom_fbr_status",
        "custom_fbr_invoice_number",
        "custom_fbr_sandbox",
        "custom_fbr_correction",
    ]
    if doctype == "Sales Invoice":
        # POS Invoices are counted one by one.
        filters["is_consolidated"] = 0
        fields += ["is_debit_note", "custom_fbr_is_advance"]
    invoices = {row.name: row for row in frappe.get_all(doctype, filters=filters, fields=fields)}
    invoice = frappe.qb.DocType(doctype)
    amounts = get_amounts(
        doctype,
        (invoice.company == company) & (invoice.posting_date == date) & (invoice.docstatus == 1),
    )
    for row in invoices.values():
        row.update(amounts[row.name])
        row.fbr_status = get_fbr_status(row)
        # What only the test system accepted has not been reported.
        row.custom_fbr_invoice_number = get_invoice_number(row)
        if cint(row.is_return):
            row.kind = "Return"
        elif cint(row.custom_fbr_is_advance):
            row.kind = "Advance Receipt Invoice"
        else:
            row.kind = "Debit Note" if cint(row.is_debit_note) else "Invoice"
    return list(invoices.values())


def get_amounts(doctype, condition):
    """{invoice: its `AMOUNT_FIELDS`} in company currency, without what advance receipt invoices
    have covered."""
    invoice, item = frappe.qb.DocType(doctype), frappe.qb.DocType(f"{doctype} Item")
    amounts = defaultdict(lambda: dict.fromkeys(AMOUNT_FIELDS, 0.0))
    value = item.base_net_amount
    if doctype == "Sales Invoice":
        value = value - IfNull(item.custom_fbr_advance_value, 0) * invoice.conversion_rate
    for name, amount in (
        frappe.qb.from_(invoice)
        .inner_join(item)
        .on(item.parent == invoice.name)
        .select(invoice.name, Sum(value))
        .where(condition)
        .groupby(invoice.name)
    ).run():
        amounts[name]["value"] = flt(amount, 2)

    tax = frappe.qb.DocType("Sales Taxes and Charges")
    buckets = {}
    for name, account, amount in (
        frappe.qb.from_(invoice)
        .inner_join(tax)
        .on((tax.parent == invoice.name) & (tax.parenttype == doctype))
        .select(invoice.name, tax.account_head, Sum(tax.base_tax_amount_after_discount_amount))
        .where(condition)
        .groupby(invoice.name, tax.account_head)
    ).run():
        if account not in buckets:
            buckets[account] = TAX_FIELDS.get(classify_tax_account(account))
        if fieldname := buckets[account]:
            amounts[name][fieldname] = flt(amounts[name][fieldname] + flt(amount), 2)
    return amounts


def _get_reported_amounts(doctype, company, date):
    """{FBR Invoice Number: what FBR was sent} for the invoices of a day."""
    invoice, log = frappe.qb.DocType(doctype), frappe.qb.DocType("FBR Logs")
    amounts = {}
    for row in (
        frappe.qb.from_(invoice)
        .inner_join(log)
        .on(log.fbr_invoice_number == invoice.custom_fbr_invoice_number)
        .select(log.document_name, log.fbr_invoice_number, log.request_payload, log.digital_signature)
        .where((log.document_type == doctype) & (log.status == "Success"))
        .where((invoice.company == company) & (invoice.posting_date == date))
        .where((invoice.docstatus == 1) & (IfNull(invoice.custom_fbr_invoice_number, "") != ""))
        .orderby(log.creation)
    ).run(as_dict=True):
        entry = amounts[row.fbr_invoice_number] = frappe._dict(
            document_name=row.document_name, signed=bool(row.digital_signature), value=None
        )
        try:
            items = json.loads(decrypt_text(row.request_payload))["items"]
        except (UnreadableRecordError, ValueError, KeyError, TypeError):
            continue
        entry.item_count = len(items)
        entry.value = sum(flt(item.get("valueSalesExcludingST")) for item in items)
        entry.tax = sum(flt(item.get(fieldname)) for item in items for fieldname in PAYLOAD_TAX_FIELDS)
    return amounts


# ============================================================
# SEAL
# ============================================================


def _combine(values):
    return hashlib.sha256("\n".join(cstr(value) for value in values).encode()).hexdigest()


def make_day_seal(company, date, previous_closing=None):
    """Fingerprint of everything FBR accepted, or had corrected, on a day."""
    from fbr_e_invoicing.fbr_e_invoicing.doctype.fbr_logs.fbr_logs import RETAINED_STATUSES

    log = frappe.qb.DocType("FBR Logs")
    hashes, problems = {}, []
    for doctype in SUPPORTED_DOCTYPES:
        invoice = frappe.qb.DocType(doctype)
        for row in (
            frappe.qb.from_(log)
            .inner_join(invoice)
            .on(invoice.name == log.document_name)
            .select(log.star)
            .where((log.document_type == doctype) & (invoice.company == company))
            .where(log.status.isin(RETAINED_STATUSES))
            .where((IfNull(log.fbr_invoice_number, "") != "") & (IfNull(log.sandbox, 0) == 0))
            .where((log.submitted_at >= getdate(date)) & (log.submitted_at < add_days(date, 1)))
        ).run(as_dict=True):
            try:
                row.update(
                    request_payload=decrypt_text(row.request_payload),
                    response_data=decrypt_text(row.response_data),
                )
            except UnreadableRecordError as error:
                problems.append(f"{row.name}: {error}")
            hashes[row.name] = get_record_hash(row)

    previous_seal = frappe.db.get_value("FBR Closing", previous_closing, "seal") if previous_closing else ""
    return frappe._dict(
        seal=_combine([previous_seal, *(hashes[name] for name in sorted(hashes))]),
        record_count=len(hashes),
        problems=problems,
    )


def verify_day(name):
    """[] if the records of a closed day are as they were, else what is wrong."""
    closing = frappe.db.get_value(
        "FBR Closing",
        name,
        ["company", "from_date", "previous_closing", "seal", "record_count"],
        as_dict=True,
    )
    now = make_day_seal(closing.company, closing.from_date, closing.previous_closing)
    if now.seal == closing.seal:
        return []
    return now.problems or [
        _("{0}: the records of this day do not match its seal ({1} sealed, {2} found).").format(
            name, closing.record_count, now.record_count
        )
    ]


def log_problems(closing, problems):
    """One incident per kind and day, even if the week and the month find it again."""
    if not is_live(closing.company):
        return
    grouped = defaultdict(list)
    for incident_type, date, text in problems:
        grouped[(incident_type, getdate(date))].append(text)
    for (incident_type, date), texts in grouped.items():
        day_closing = frappe.db.get_value(
            "FBR Closing",
            {
                "company": closing.company,
                "period_type": DAY,
                "from_date": date,
                "docstatus": 1,
            },
        )
        record_incident(
            closing.company,
            incident_type,
            "\n".join(texts[:MAX_LISTED]),
            reference=frappe._dict(doctype="FBR Closing", name=day_closing or closing.name),
        )
