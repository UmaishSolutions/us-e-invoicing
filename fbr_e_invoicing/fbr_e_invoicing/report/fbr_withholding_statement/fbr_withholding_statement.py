# Copyright (c) 2027, Umaish Solutions and contributors
# For license information, please see license.txt

"""What the quarterly statement under section 165 of the Income Tax Ordinance needs, and what is still
missing for it. The columns are in the order of the form in IRIS."""

import frappe
from frappe import _
from frappe.utils import cint, flt, format_date

from fbr_e_invoicing.api.fbr_withholding import (
    Deposits,
    get_entries,
    get_parties,
    get_problems,
    get_statement_date,
    may_see_party,
)
from fbr_e_invoicing.utils import get_report_column


def execute(filters=None):
    filters = frappe._dict(filters or {})
    if not (filters.company and filters.from_date and filters.to_date):
        return get_columns(), []
    # An auditor may only select a Company.
    right = "read" if frappe.has_permission("Company", "read", doc=filters.company) else "select"
    frappe.has_permission("Company", right, doc=filters.company, throw=True)
    rows = [
        row
        for row in get_entries(
            filters.company,
            filters.from_date,
            filters.to_date,
            filters.section,
            filters.party_type,
            filters.party,
        )
        if may_see_party(row.party_type, row.party)
    ]
    parties = get_parties(rows)
    deposits = Deposits(filters.company, filters.from_date, filters.to_date)
    for row in rows:
        party = parties.get((row.party_type, row.party)) or frappe._dict()
        paid_with = [deposit for deposit, _amount in deposits.get(row)]
        row.problems = get_problems(row, party, deposits)
        row.update(
            {
                "party_name": party.title or row.party,
                "tax_id": party.tax_id,
                "filer_status": party.filer_status,
                "cpr_no": ", ".join(deposit.cpr_no for deposit in paid_with),
                "deposited_on": max((deposit.deposited_on for deposit in paid_with), default=None),
                "not_deposited": deposits.get_open(row),
                "company": filters.company,
                "what_to_check": " ".join(row.problems),
            }
        )
    summary = get_summary(rows, filters.company)
    if cint(filters.only_to_check):
        rows = [row for row in rows if row.problems]
    message = _("The statement about this quarter is due on {0}, also if nothing was withheld.").format(
        frappe.bold(format_date(get_statement_date(filters.to_date)))
    )
    return get_columns(), rows, message, None, summary


def get_columns():
    def amount(label, fieldname, width=120):
        currency = "Company:company:default_currency"
        return get_report_column(label, fieldname, width, fieldtype="Currency", options=currency)

    return [
        get_report_column(_("NTN / CNIC"), "tax_id", 142),
        get_report_column(_("Name"), "party_name", 180),
        get_report_column(_("Date"), "withholding_date", 112, fieldtype="Date"),
        get_report_column(_("Section"), "section", 90),
        get_report_column(_("On Account Of"), "description", 150),
        amount(_("Amount"), "taxable_amount"),
        get_report_column(
            _("Reduced Rate Certificate"),
            "lower_deduction_certificate",
            120,
            fieldtype="Link",
            options="Lower Deduction Certificate",
        ),
        get_report_column(_("Rate"), "tax_rate", 70, fieldtype="Percent", disable_total=1),
        amount(_("Tax"), "withholding_amount"),
        get_report_column(_("What to Check"), "what_to_check", 330),
        get_report_column(_("CPR No"), "cpr_no", 210),
        get_report_column(_("Deposited On"), "deposited_on", 120, fieldtype="Date"),
        get_report_column(_("Filer Status"), "filer_status", 130),
        get_report_column(_("Party Type"), "party_type", 100),
        get_report_column(_("Party"), "party", 160, fieldtype="Dynamic Link", options="party_type"),
        get_report_column(_("Withheld On"), "withholding_doctype", 140),
        get_report_column(
            _("Document"), "withholding_name", 190, fieldtype="Dynamic Link", options="withholding_doctype"
        ),
    ]


def get_summary(rows, company):
    currency = frappe.get_cached_value("Company", company, "default_currency")
    to_check = [row for row in rows if row.problems]

    open_amount = flt(sum(row.not_deposited for row in rows), 2)
    withheld = flt(sum(flt(row.withholding_amount) for row in rows), 2)
    return [
        {"label": _("Tax Withheld"), "value": withheld, "datatype": "Currency", "currency": currency},
        {
            "label": _("Without a Deposit"),
            "value": open_amount,
            "datatype": "Currency",
            "currency": currency,
            # Only what is late is in the next box.
            "indicator": "" if open_amount else "Green",
        },
        {
            "label": _("Entries to Check"),
            "value": len(to_check),
            "datatype": "Int",
            "indicator": "Red" if to_check else "Green",
        },
    ]
