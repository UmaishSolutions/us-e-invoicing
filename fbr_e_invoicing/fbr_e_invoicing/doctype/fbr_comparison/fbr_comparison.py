# Copyright (c) 2027, Umaish Solutions and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.model.naming import make_autoname
from frappe.utils import cint, getdate, now_datetime

from fbr_e_invoicing.api import fbr_comparison
from fbr_e_invoicing.utils import is_fbr_enabled


class FBRComparison(Document):
    """The invoices that FBR's portal lists for a period, against the ones in ERPNext."""

    def autoname(self):
        abbr = frappe.get_cached_value("Company", self.company, "abbr")
        self.name = make_autoname(f"{abbr}-{self.compare}-{self.from_date}-.##")

    def validate(self):
        if getdate(self.from_date) > getdate(self.to_date):
            frappe.throw(_("From Date has to be before To Date."))
        if not is_fbr_enabled(self.company):
            frappe.throw(_("FBR is not enabled on Company {0}").format(self.company))
        self.currency = frappe.get_cached_value("Company", self.company, "default_currency")
        if self.has_value_changed("file"):
            # The new list may have other columns.
            self.amount_column = self.status_column = None
        self.flags.results = fbr_comparison.compare(self)
        self.compared_on = now_datetime()

    def on_update(self):
        fbr_comparison.save_results(self.flags.results or {})

    @frappe.whitelist()
    def enter_suggested_numbers(self):
        """Give the invoices found for "Only at FBR" their numbers, and compare again."""
        self.check_permission("write")
        rows = [row for row in self.differences if cint(row.suggested) and row.document_name]
        skipped = fbr_comparison.enter_numbers(rows)
        self.save()
        return {"entered": len(rows) - len(skipped), "skipped": skipped}
