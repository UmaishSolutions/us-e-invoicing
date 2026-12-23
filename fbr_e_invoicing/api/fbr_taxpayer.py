"""Whether customers and suppliers are active taxpayers.

Further tax is due on sales to somebody who is not (section 3(1A) of the Sales Tax Act), and input
tax is at risk on purchases from them. FBR changes its list all the time, so everybody with a tax
number is asked about once a week, in the background.
"""

import random

import frappe
from frappe import _
from frappe.utils import add_to_date, cint, now_datetime

from fbr_e_invoicing.api.fbr_reference import (
    BUYER_TAX_ID_LENGTHS,
    get_active_taxpayer_status,
    get_buyer_identity,
    get_live_registration_type,
    normalise_tax_id,
)
from fbr_e_invoicing.utils import get_enabled_companies, get_setting, get_token, is_live

ACTIVE, INACTIVE, NOT_REGISTERED = "Active", "Inactive", "Not Registered"
STATUS_FIELD, CHECKED_FIELD = "custom_fbr_taxpayer_status", "custom_fbr_checked_on"
# The fields that a tax number can be in.
NUMBER_FIELDS = {"Customer": ("tax_id", "ntn", "nic"), "Supplier": ("tax_id",)}

VALID_DAYS = 7
# Customers and suppliers each, so that many customers do not keep the suppliers waiting.
MAX_PER_DAY = 500
# More than this takes longer than a user waits.
MAX_AT_ONCE = 20
MAX_WITHOUT_ANSWER = 3


def get_tax_id(doctype, row):
    if doctype == "Supplier":
        return normalise_tax_id(row.tax_id)
    row.custom_fbr_registration_type = None
    return get_buyer_identity(row)[0]


def ask_fbr(tax_id, company):
    """Active, Inactive, Not Registered, or None when FBR cannot tell."""
    on_list = get_active_taxpayer_status(tax_id, company)
    if on_list == "Active":
        return ACTIVE
    # Who is not registered at all is not on the list either.
    if get_live_registration_type(tax_id, company) == "Unregistered":
        return NOT_REGISTERED
    return INACTIVE if on_list else None


def check_party(doctype, name, company):
    """Ask FBR about one of them and save the answer. Returns it, "" without a tax number."""
    row = frappe.db.get_value(doctype, name, NUMBER_FIELDS[doctype], as_dict=True)
    tax_id = get_tax_id(doctype, row)
    if len(tax_id) not in BUYER_TAX_ID_LENGTHS:
        return ""
    status = ask_fbr(tax_id, company)
    if status:
        frappe.db.set_value(
            doctype,
            name,
            {STATUS_FIELD: status, CHECKED_FIELD: now_datetime()},
            update_modified=False,
        )
    return status


def forget_status(doc, method=None):
    """`validate` of Customer and Supplier: the answer was about another number."""
    before = doc.get_doc_before_save()
    if before and get_tax_id(doc.doctype, _get_numbers(before)) != get_tax_id(doc.doctype, _get_numbers(doc)):
        doc.update({STATUS_FIELD: None, CHECKED_FIELD: None})


def _get_numbers(doc):
    return frappe._dict({fieldname: doc.get(fieldname) for fieldname in NUMBER_FIELDS[doc.doctype]})


def get_company_to_ask():
    """FBR only answers with the token of a Company, no matter which."""
    companies = [name for name in get_enabled_companies() if get_token(name)]
    return next((name for name in companies if is_live(name)), next(iter(companies), None))


@frappe.whitelist(methods=["POST"])
def check_taxpayers(doctype: str, names: list[str] | str):
    """Ask FBR about these Customers or Suppliers now. Many of them are checked in the background."""
    if doctype not in NUMBER_FIELDS:
        frappe.throw(_("Only Customers and Suppliers can be checked."))
    names = list(dict.fromkeys(frappe.parse_json(names)))
    for name in names:
        frappe.has_permission(doctype, "write", doc=name, throw=True)
    company = get_company_to_ask()
    if not company:
        frappe.throw(_("No Company has a token for FBR yet."))
    if len(names) > MAX_AT_ONCE:
        frappe.enqueue(
            "fbr_e_invoicing.api.fbr_taxpayer.check_parties",
            queue="long",
            party_type=doctype,
            names=names,
            company=company,
        )
        return {"queued": len(names)}
    return {"statuses": check_parties(doctype, names, company)}


def check_parties(party_type, names, company):
    """{name: status} of those that could be asked about, until FBR stops answering."""
    statuses, unanswered = {}, 0
    for name in names:
        statuses[name] = check_party(party_type, name, company)
        unanswered = unanswered + 1 if statuses[name] is None else 0
        if unanswered >= MAX_WITHOUT_ANSWER:
            break
        # A long list is worth keeping as far as it got.
        frappe.db.commit()  # nosemgrep
    return statuses


def check_due_taxpayers():
    """Every night: those that were never asked about, and those whose answer is a week old."""
    if not cint(get_setting("check_taxpayers")):
        return
    company = get_company_to_ask()
    if not company or not is_live(company):
        return
    for doctype, fields in NUMBER_FIELDS.items():
        rows = frappe.get_all(
            doctype,
            filters={"disabled": 0},
            or_filters={fieldname: ["is", "set"] for fieldname in fields},
            fields=["name", CHECKED_FIELD, *fields],
        )
        due_before = add_to_date(now_datetime(), days=-VALID_DAYS)
        due = [
            row
            for row in rows
            if (not row[CHECKED_FIELD] or row[CHECKED_FIELD] < due_before)
            and len(get_tax_id(doctype, row)) in BUYER_TAX_ID_LENGTHS
        ]
        # In another order every night: a few that FBR never answers must not end it each time.
        random.shuffle(due)
        due.sort(key=lambda row: (row[CHECKED_FIELD] is not None, row[CHECKED_FIELD] or 0))
        statuses = check_parties(doctype, [row.name for row in due[:MAX_PER_DAY]], company)
        if None in list(statuses.values())[-1:]:
            return
