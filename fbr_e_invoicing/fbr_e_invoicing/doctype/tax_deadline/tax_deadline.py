# Copyright (c) 2027, Umaish Solutions and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cstr, getdate, nowdate

from fbr_e_invoicing.api.fbr_deadlines import DEADLINE, DONE, OBLIGATIONS, get_title


class TaxDeadline(Document):
    """Something that is due at FBR or a province. The usual ones are created every night."""

    def validate(self):
        self.title = cstr(self.title).strip()
        if self.obligation in OBLIGATIONS:
            self.title = get_title(self.obligation, self.from_date, self.to_date)
        elif not self.title:
            frappe.throw(_("Enter a Title that says what is due."), frappe.MandatoryError)
        if not self.first_due_date:
            self.first_due_date = self.due_date
        if self.from_date and self.to_date and getdate(self.from_date) > getdate(self.to_date):
            frappe.throw(_("To Date cannot be before From Date."))
        self.check_done()
        self.check_others()

    def check_done(self):
        if self.status != DONE:
            self.done_on = self.reference_no = None
            self.amount = 0
            return
        self.done_on = self.done_on or nowdate()
        if getdate(self.done_on) > getdate(nowdate()):
            frappe.throw(_("Done On cannot be in the future."))

    def check_others(self):
        if self.obligation not in OBLIGATIONS or not self.to_date:
            return
        filters = {
            "name": ["!=", cstr(self.name)],
            "company": self.company,
            "obligation": self.obligation,
            "to_date": self.to_date,
        }
        if other := frappe.db.get_value(DEADLINE, filters):
            link = frappe.utils.get_link_to_form(DEADLINE, other)
            frappe.throw(_("{0} is there already: {1}").format(self.title, link), frappe.DuplicateEntryError)
