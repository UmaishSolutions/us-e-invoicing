"""Whether customers and suppliers are registered, active taxpayers, and filers.

FBR's interface for digital invoicing only answers about sales tax: whether somebody is registered,
and whether they are on the Active Taxpayers List. Further tax is due on sales to somebody who is not
(section 3(1A) of the Sales Tax Act), and input tax is at risk on purchases from them.

Who is a filer of income tax pays lower rates of withholding and advance tax. FBR has no interface
for that, but section 2(1A) of the Sales Tax Act says who is an active taxpayer: only a registered
person who has filed the income tax return, too. So:

- active: a filer.
- registered, but not active: likely a non-filer. The reason can also be a missing sales tax return,
  a missing withholding statement or a suspended registration.
- not registered: nothing is known. Many who file their income tax return need not register.

FBR itself answers the question by SMS. What somebody enters from there counts more than this.

FBR may know somebody by the CNIC who is known here by the NTN. So it is asked about every number
that there is.
"""

import random
import re
import time

import frappe
import requests
from frappe import _
from frappe.utils import (
    add_days,
    add_to_date,
    cint,
    create_batch,
    cstr,
    format_date,
    getdate,
    now_datetime,
)

from fbr_e_invoicing.api.fbr_reference import (
    BUYER_TAX_ID_LENGTHS,
    get_active_taxpayer_status,
    get_live_registration_type,
    normalise_tax_id,
)
from fbr_e_invoicing.utils import can_look_up, get_enabled_companies, get_setting, is_live

ACTIVE, INACTIVE, NOT_REGISTERED = "Active", "Inactive", "Not Registered"
FILER, LIKELY_NON_FILER, NON_FILER = "Filer", "Likely Non-Filer", "Non-Filer"
NTN, CNIC, STN = "NTN", "CNIC", "STN"

STATUS_FIELD, CHECKED_FIELD = "custom_fbr_taxpayer_status", "custom_fbr_checked_on"
# The date is only there if somebody has entered the status by hand.
FILER_FIELD, FILER_DATE_FIELD = "custom_fbr_filer_status", "custom_fbr_filer_date"
RESULT_FIELDS = (STATUS_FIELD, CHECKED_FIELD, FILER_FIELD, FILER_DATE_FIELD)
REGISTRATION_FIELD = "custom_fbr_registration_type"
# The fields that a number can be in. Invoices carry the first one that is filled in, but never the STN.
NUMBER_FIELDS = {
    "Customer": {"tax_id": NTN, "ntn": NTN, "nic": CNIC, "stn": STN},
    "Supplier": {"tax_id": NTN, "custom_cnic": CNIC, "custom_stn": STN},
}
CNIC_FIELDS = {"Customer": "nic", "Supplier": "custom_cnic"}
TYPE_FIELDS = {"Customer": "customer_type", "Supplier": "supplier_type"}
# Everything that the functions here want to know about somebody.
PARTY_FIELDS = {
    doctype: ["name", TYPE_FIELDS[doctype], *NUMBER_FIELDS[doctype], *fields]
    for doctype, fields in (
        ("Customer", [REGISTRATION_FIELD, "default_currency"]),
        ("Supplier", ["country", "tax_withholding_category"]),
    )
}
for fields in PARTY_FIELDS.values():
    fields += RESULT_FIELDS

VALID_DAYS = 7
# FBR's answer by SMS is about today. Who files late is a non-filer until then.
VALID_DAYS_BY_HAND = 90
# Customers and suppliers each, so that many customers do not keep the suppliers waiting.
MAX_PER_DAY = 500
# The same for the time, if FBR is slow: a job in the background may take 25 minutes.
MAX_SECONDS_PER_NIGHT = 600
# How long a user waits. The rest is done in the background.
MAX_SECONDS = 40
# So many are asked about in one job there, even if each answer takes some seconds.
MAX_PER_JOB = 100
MAX_WITHOUT_ANSWER = 3


# ============================================================
# THE NUMBERS OF A CUSTOMER OR SUPPLIER
# ============================================================


def get_numbers(doctype, row):
    """{number: NTN, CNIC or STN} of those that can be asked about, in the order of the fields."""
    numbers = {}
    if row.get("country") not in (None, "", "Pakistan"):
        # The tax number of another country can look like an NTN.
        return numbers
    for fieldname, kind in NUMBER_FIELDS[doctype].items():
        number = normalise_tax_id(row.get(fieldname))
        if kind == NTN and len(number) == 13:
            kind = CNIC
        lengths = BUYER_TAX_ID_LENGTHS if kind == NTN else {13}
        if len(number) in lengths:
            numbers.setdefault(number, kind)
    return numbers


def get_number_on_invoices(doctype, row):
    """What FBR gets on an invoice. The number of a supplier is at the start of its own numbers."""
    return next(
        (
            normalise_tax_id(row.get(fieldname))
            for fieldname, kind in NUMBER_FIELDS[doctype].items()
            if kind != STN and row.get(fieldname)
        ),
        "",
    )


def format_cnic(value):
    """3520212345671 -> 35202-1234567-1. Anything else stays as it is."""
    digits = re.sub(r"[\s-]", "", cstr(value))
    return f"{digits[:5]}-{digits[5:12]}-{digits[12]}" if re.fullmatch(r"\d{13}", digits) else value


def on_party_validate(doc, method=None):
    """`validate` of Customer and Supplier."""
    cnic_field = CNIC_FIELDS[doc.doctype]
    doc.set(cnic_field, format_cnic(doc.get(cnic_field)))
    before = doc.get_doc_before_save() or frappe._dict()
    _warn_about_numbers(doc, before)
    if before and cstr(before.get(CHECKED_FIELD)) != cstr(doc.get(CHECKED_FIELD)):
        # FBR has answered since the form was opened.
        doc.update({fieldname: before.get(fieldname) for fieldname in RESULT_FIELDS})
    new_status = cstr(before.get(FILER_FIELD)) != cstr(doc.get(FILER_FIELD))
    new_date = cstr(before.get(FILER_DATE_FIELD)) != cstr(doc.get(FILER_DATE_FIELD))
    if new_status and not new_date:
        doc.set(FILER_DATE_FIELD, getdate())
    if (new_status or new_date) and not (doc.get(FILER_FIELD) and doc.get(FILER_DATE_FIELD)):
        # Cleared by hand: what FBR's interface says shall count again.
        doc.update({FILER_DATE_FIELD: None, CHECKED_FIELD: None})
    if get_numbers(doc.doctype, before) != get_numbers(doc.doctype, doc):
        # The answers were about other numbers.
        doc.update({STATUS_FIELD: None, CHECKED_FIELD: None})
        if not (new_status or new_date):
            doc.update({FILER_FIELD: None, FILER_DATE_FIELD: None})


def _warn_about_numbers(doc, before):
    problems = []
    for fieldname, kind in NUMBER_FIELDS[doc.doctype].items():
        number = normalise_tax_id(doc.get(fieldname))
        # A Tax ID can be one of another country.
        if not number or fieldname == "tax_id" or before.get(fieldname) == doc.get(fieldname):
            continue
        if kind == CNIC and not re.fullmatch(r"\d{13}", number):
            problems.append(_("The CNIC must have 13 digits, for example 35202-1234567-1."))
        elif kind == NTN and len(number) not in BUYER_TAX_ID_LENGTHS:
            problems.append(_("An NTN has 7 characters and a check digit, for example 1234567-8."))
    if problems:
        frappe.msgprint("<br>".join(problems), indicator="orange", alert=True)


# ============================================================
# ASKING FBR
# ============================================================


def ask_fbr(numbers, company, thorough=False):
    """[{number, kind, sales_tax, registration}]: what FBR says about these numbers. Unless it has to
    be `thorough`, only until one of them is found active."""
    answers = []
    for number, kind in numbers.items():
        sales_tax = get_active_taxpayer_status(number, company, fresh=True)
        registration = "Registered"
        if thorough or sales_tax != "Active":
            registration = get_live_registration_type(number, company, fresh=True)
        answers.append(frappe._dict(number=number, kind=kind, sales_tax=sales_tax, registration=registration))
        if sales_tax == "Active" and not thorough:
            break
    return answers


def get_sales_tax_status(answers):
    """Active, Inactive or Not Registered: the best of the answers. None if FBR gave none, and "" if
    nothing can be concluded from them."""
    found = []
    for answer in answers:
        if answer.sales_tax == "Active":
            return ACTIVE
        if answer.kind == STN and answer.registration != "Registered":
            # FBR does not say whether it can be asked with an STN at all. So this proves nothing.
            continue
        if answer.registration == "Unregistered":
            # Who is not registered at all is not on the list either.
            found.append(NOT_REGISTERED)
        else:
            found.append(INACTIVE if answer.sales_tax else None)
    if None in found or not any(answer.sales_tax or answer.registration for answer in answers):
        return None
    return INACTIVE if INACTIVE in found else NOT_REGISTERED if found else ""


def get_filer_status(sales_tax_status, answers):
    """Filer, Likely Non-Filer, or "" if nothing can be concluded about income tax."""
    if sales_tax_status == ACTIVE:
        return FILER
    if sales_tax_status == INACTIVE and any(answer.registration == "Registered" for answer in answers):
        return LIKELY_NON_FILER
    return ""


def check_party(doctype, name, company, thorough=False):
    """Ask FBR about one of them and save the answer. Returns what is known afterwards.

    Without a `company` whose token FBR accepts, nobody is asked.
    """
    row = _get_row(doctype, name)
    numbers = get_numbers(doctype, row)
    answers = ask_fbr(numbers, company, thorough) if numbers and company else []
    if answers:
        # FBR takes its time, and somebody may have saved the form meanwhile. So a new look at it.
        # What a long list has brought so far is worth keeping, too.
        frappe.db.commit()  # nosemgrep
        row = _get_row(doctype, name)
        if get_numbers(doctype, row) != numbers:
            answers = []
    status = get_sales_tax_status(answers) if numbers else ""
    values = {}
    if numbers and status is not None:
        values = {STATUS_FIELD: status or None, CHECKED_FIELD: now_datetime()}
        if not row[FILER_DATE_FIELD]:
            values[FILER_FIELD] = get_filer_status(status, answers) or None
    if doctype == "Customer":
        # The answer about the number that FBR gets on invoices.
        on_invoices = get_number_on_invoices(doctype, row)
        for answer in answers:
            if answer.number == on_invoices and answer.registration:
                values[REGISTRATION_FIELD] = answer.registration
    if values:
        frappe.db.set_value(doctype, name, values, update_modified=False)
        _note_changes(doctype, row, values)
        row.update(values)
    hint = _get_number_hint(doctype, row, answers)
    return frappe._dict(
        name=name,
        title=row.title,
        has_number=bool(numbers),
        answered=not numbers or status is not None,
        sales_tax=row[STATUS_FIELD],
        filer=row[FILER_FIELD],
        filer_date=row[FILER_DATE_FIELD],
        answers=answers,
        advice=[*([hint] if hint else []), *get_advice(doctype, row)],
    )


def _note_changes(doctype, row, values):
    """On the timeline, so that somebody can prove later what was known on which day."""
    for fieldname in (STATUS_FIELD, FILER_FIELD, REGISTRATION_FIELD):
        before, value = row.get(fieldname), values.get(fieldname)
        if fieldname not in values or not before or before == value:
            continue
        label = _(frappe.get_meta(doctype).get_label(fieldname))
        now = _(value) if value else _("Not Known")
        frappe.get_doc(
            doctype="Comment",
            comment_type="Info",
            reference_doctype=doctype,
            reference_name=row.name,
            content=_("{0} changed from {1} to {2}.").format(label, _(before), now),
        ).insert(ignore_permissions=True)


def _get_row(doctype, name):
    fields = [*PARTY_FIELDS[doctype], f"{doctype.lower()}_name as title"]
    return frappe.db.get_value(doctype, name, fields, as_dict=True)


def get_company_to_ask():
    """FBR only answers with the token of a Company, no matter which."""
    companies = [name for name in get_enabled_companies() if can_look_up(name)]
    return next((name for name in companies if is_live(name)), next(iter(companies), None))


def get_company_to_ask_unasked():
    """The same for what the app does by itself: only if that is wanted, and only once a Company is live."""
    company = get_company_to_ask() if cint(get_setting("check_taxpayers")) else None
    return company if company and is_live(company) else None


def _check_access(doctype, names):
    if doctype not in NUMBER_FIELDS:
        frappe.throw(_("Only Customers and Suppliers can be checked."))
    for name in names:
        frappe.has_permission(doctype, "write", doc=name, throw=True)


@frappe.whitelist(methods=["POST"])
def check_new_numbers(doctype: str, name: str):
    """Called by the form after saving. Returns the new values of its fields, if FBR has been asked."""
    _check_access(doctype, [name])
    company = get_company_to_ask_unasked()
    if not company:
        return None
    check_parties(doctype, [name], company)
    fields = [*RESULT_FIELDS, *([REGISTRATION_FIELD] if doctype == "Customer" else [])]
    return frappe.db.get_value(doctype, name, fields, as_dict=True)


@frappe.whitelist(methods=["POST"])
def check_taxpayers(doctype: str, names: list[str] | str):
    """Ask FBR about these Customers or Suppliers now. What takes too long is done in the background."""
    names = list(dict.fromkeys(frappe.parse_json(names)))
    _check_access(doctype, names)
    company = get_company_to_ask()
    results, silent = check_parties(doctype, names, company, thorough=len(names) == 1, seconds=MAX_SECONDS)
    waiting = [] if silent else names[len(results) :]
    for batch in create_batch(waiting, MAX_PER_JOB):
        frappe.enqueue(
            "fbr_e_invoicing.api.fbr_taxpayer.check_parties",
            queue="long",
            party_type=doctype,
            names=batch,
            company=company,
        )
    return {
        "results": results,
        "queued": len(waiting),
        "silent": silent,
        "has_token": bool(company),
    }


def check_parties(party_type, names, company, thorough=False, seconds=None):
    """(results of those that were asked about, whether FBR has stopped answering)."""
    results, unanswered, start = [], 0, time.monotonic()
    for name in names:
        try:
            result = check_party(party_type, name, company, thorough)
        except requests.RequestException:
            # Nobody else would get an answer now.
            return results, True
        results.append(result)
        unanswered = unanswered + 1 if company and not result.answered else 0
        if unanswered >= MAX_WITHOUT_ANSWER:
            return results, True
        if seconds and time.monotonic() - start > seconds:
            break
    return results, False


def check_due_taxpayers():
    """Every night: those that were never asked about, and those whose answer is a week old."""
    company = get_company_to_ask_unasked()
    if not company:
        return
    for doctype in NUMBER_FIELDS:
        due_before = add_to_date(now_datetime(), days=-VALID_DAYS)
        parties = frappe.get_all(
            doctype,
            filters={"disabled": 0},
            or_filters={fieldname: ["is", "set"] for fieldname in NUMBER_FIELDS[doctype]},
            fields=PARTY_FIELDS[doctype],
        )
        due = [
            row
            for row in parties
            if (not row[CHECKED_FIELD] or row[CHECKED_FIELD] < due_before) and get_numbers(doctype, row)
        ]
        # In another order every night: a few that FBR never answers must not end it each time.
        random.shuffle(due)
        due.sort(key=lambda row: (row[CHECKED_FIELD] is not None, row[CHECKED_FIELD] or 0))
        _results, silent = check_parties(
            doctype, [row.name for row in due[:MAX_PER_DAY]], company, seconds=MAX_SECONDS_PER_NIGHT
        )
        if silent:
            return


# ============================================================
# WHAT IT MEANS
# ============================================================


def get_advice(doctype, row):
    """What to do about the status of a customer or supplier, in sentences."""
    numbers = get_numbers(doctype, row)
    on_invoices = get_number_on_invoices(doctype, row)
    customer = doctype == "Customer"
    abroad = row.get("country") not in (None, "", "Pakistan")
    if abroad or not (numbers or on_invoices):
        # Private persons need not say who they are, and other currencies are for exports.
        private = customer and row.get(TYPE_FIELDS[doctype]) == "Individual"
        if abroad or private or row.get("default_currency") not in (None, "", "PKR"):
            return []
        return [_("Enter the NTN or CNIC. Without one, FBR cannot be asked.")]
    advice = []
    if on_invoices and on_invoices not in numbers:
        advice.append(_("{0} is no NTN or CNIC.").format(on_invoices))
    elif not on_invoices and numbers:
        advice.append(_("Enter the NTN or CNIC: invoices need one of them, and the STN is not enough."))
    if row.get(STATUS_FIELD) in (INACTIVE, NOT_REGISTERED):
        advice.append(
            _("Further tax is usually due on what you sell them.")
            if customer
            else _("The input tax on what you buy from them is at risk.")
        )
        if CNIC not in numbers.values():
            advice.append(_("If this is a sole proprietor, enter the CNIC: FBR may know them only by it."))
    return [*advice, *_get_filer_advice(doctype, row, numbers)]


def _follows_filer_status(category):
    from fbr_e_invoicing.api.fbr_withholding import GROUPS, get_groups_with_rates

    return bool(get_groups_with_rates(category) & set(GROUPS))


def _get_filer_advice(doctype, row, numbers):
    filer, by_hand_on = row.get(FILER_FIELD), row.get(FILER_DATE_FIELD)
    advice = []
    if filer in (NON_FILER, LIKELY_NON_FILER):
        category = row.get("tax_withholding_category")
        if doctype == "Customer":
            text = _("If you collect advance tax (sections 236G and 236H), the rate for non-filers applies.")
        elif category and _follows_filer_status(category):
            if filer == NON_FILER:
                text = _("Income tax is withheld at the rate for non-filers.")
            else:
                text = _(
                    "Income tax is withheld at the rate of filers until the Filer Status says {0}."
                ).format(_(NON_FILER))
        elif category:
            text = _("Income tax is usually withheld at twice the rate of filers. Check {0}.").format(
                category
            )
        else:
            text = _("Income tax is usually withheld at twice the rate of filers.")
        advice.append(text)

    # People are on FBR's list by their CNIC.
    known = [number for number, kind in numbers.items() if kind == CNIC]
    known += [number for number, kind in numbers.items() if kind == NTN]
    if not known:
        return advice
    sms = _('Send "ATL {0}" by SMS to 9966. Enter the answer as Filer Status, with the date.').format(
        known[0]
    )
    if by_hand_on:
        if getdate(by_hand_on) < getdate(add_days(getdate(), -VALID_DAYS_BY_HAND)):
            old = _("The Filer Status is of {0}. Ask FBR again:").format(format_date(by_hand_on))
            advice.append(f"{old} {sms}")
    elif filer == LIKELY_NON_FILER:
        advice.append(_("Make sure first, there can be other reasons for not being active:") + f" {sms}")
    elif doctype == "Supplier" and not filer and row.get(CHECKED_FIELD):
        advice.append(_("Whether they are a filer cannot be concluded from FBR's answer:") + f" {sms}")
    return advice


def _get_number_hint(doctype, row, answers):
    """If FBR knows a customer by another number than the one on invoices."""
    if doctype != "Customer":
        return ""
    on_invoices = get_number_on_invoices(doctype, row)
    registered = [answer for answer in answers if answer.registration == "Registered"]
    known = {answer.number for answer in registered}
    asked = {answer.number: answer for answer in answers}
    other = next((answer for answer in registered if answer.kind != STN), None)
    if on_invoices in asked and asked[on_invoices].registration and on_invoices not in known and other:
        return _(
            "FBR knows the customer by {0} {1}, but invoices are sent with {2}. Enter {1} as Tax ID, or "
            "FBR takes the customer for unregistered."
        ).format(other.kind, other.number, on_invoices)
    return ""
