# Copyright (c) 2027, Umaish Solutions and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cstr, flt, getdate, nowdate

from fbr_e_invoicing.api.fbr_withholding import DEPOSIT, Deposits, get_entries


class FBRTaxDeposit(Document):
    """What was withheld under one section in a period, and the challan it was paid with."""

    def onload(self):
        # Invoices may have been added or cancelled since it was saved.
        self.compare()

    def validate(self):
        self.cpr_no = cstr(self.cpr_no).strip()
        if not self.party_type:
            self.party = None
        self.check_dates()
        if flt(self.amount) <= 0:
            frappe.throw(_("Enter the amount that was deposited."))
        self.check_overlap()
        self.compare()
        if abs(self.difference) >= 1:
            frappe.msgprint(
                _("{0} was withheld in this period, but {1} was deposited.").format(
                    self.get_formatted("withheld_amount"), self.get_formatted("amount")
                ),
                indicator="orange",
                alert=True,
            )

    def check_dates(self):
        if getdate(self.from_date) > getdate(self.to_date):
            frappe.throw(_("Withheld To cannot be before Withheld From."))
        if getdate(self.deposited_on) < getdate(self.from_date):
            frappe.throw(_("The tax cannot be deposited before it was withheld."))
        if getdate(self.deposited_on) > getdate(nowdate()):
            frappe.throw(_("Deposited On cannot be in the future."))

    def check_overlap(self):
        """Each deduction belongs to one deposit, or a certificate would not know which to name."""
        for row in frappe.get_all(
            DEPOSIT,
            filters={
                "name": ["!=", self.name],
                "company": self.company,
                "section": self.section,
                "from_date": ["<=", self.to_date],
                "to_date": [">=", self.from_date],
            },
            fields=["name", "cpr_no", "party_type", "party"],
        ):
            if (cstr(row.party_type), cstr(row.party)) == (cstr(self.party_type), cstr(self.party)):
                frappe.throw(
                    _("{0} is already about a part of this period: {1}.").format(
                        frappe.bold(row.cpr_no), frappe.utils.get_link_to_form(DEPOSIT, row.name)
                    )
                )

    def compare(self):
        if not (self.company and self.section and self.from_date and self.to_date):
            return
        self.currency = frappe.get_cached_value("Company", self.company, "default_currency")
        entries = get_entries(
            self.company, self.from_date, self.to_date, self.section, self.party_type, self.party
        )
        if not self.party:
            # What has a deposit of its own is not part of this one.
            others = Deposits(self.company, self.from_date, self.to_date)
            others.rows = [row for row in others.rows if row.party]
            entries = [entry for entry in entries if not others.find(entry)]
        self.withheld_amount = flt(sum(flt(entry.withholding_amount) for entry in entries), 2)
        self.difference = flt(self.withheld_amount - flt(self.amount), 2)
