# Copyright (c) 2027, Umaish Solutions and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.utils import flt

from fbr_e_invoicing.api import fbr_stock_statement
from fbr_e_invoicing.api.fbr_monthly import MonthlyDocument


class FBRStockStatement(MonthlyDocument):
    """What was bought in a month and what it was used for: Annexes F and H of the sales tax return."""

    KIND = "Stock"

    def onload(self):
        self.set_onload("is_outdated", self.is_outdated())

    def before_insert(self):
        self.set_period()
        self.set_amended_from()

    def validate(self):
        self.check_period()
        self.currency = frappe.get_cached_value("Company", self.company, "default_currency")
        if not self.items:
            fbr_stock_statement.fill(self)
        for row in self.items:
            row.currency = self.currency
            fbr_stock_statement.calculate_row(row)
            if flt(row.closing_qty) < 0:
                frappe.throw(
                    _("Row {0}: more of {1} was used than there was.").format(
                        row.idx, frappe.bold(frappe.utils.escape_html(row.description))
                    )
                )
        self.update(fbr_stock_statement.get_totals(self))

    def before_submit(self):
        if not self.items:
            frappe.throw(_("Nothing was bought in this month, and nothing was left from before."))

    def get_fingerprint(self):
        return fbr_stock_statement.get_fingerprint(self)
