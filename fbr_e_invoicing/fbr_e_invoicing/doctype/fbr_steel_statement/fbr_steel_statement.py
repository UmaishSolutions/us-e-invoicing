# Copyright (c) 2027, Umaish Solutions and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.utils import cint, cstr, flt, get_first_day

from fbr_e_invoicing.api import fbr_steel_statement
from fbr_e_invoicing.api.fbr_monthly import MonthlyDocument


class FBRSteelStatement(MonthlyDocument):
    """Production and supplies of steel makers and ship breakers: Annex-K of the sales tax return."""

    KIND = "Steel"

    def onload(self):
        self.set_onload("is_outdated", self.is_outdated())
        self.set_onload("parts", fbr_steel_statement.get_parts(self))

    def before_insert(self):
        self.set_period()
        if not self.amended_from:
            # Amend copies all that was there.
            fbr_steel_statement.begin(self)
        self.set_amended_from()

    def validate(self):
        self.check_period()
        self.currency = frappe.get_cached_value("Company", self.company, "default_currency")
        if not self.supplies:
            fbr_steel_statement.fill(self)
        for row in (*self.meters, *self.supplies):
            row.currency = self.currency
        for row in self.ships:
            row.first_month = get_first_day(row.first_month)
            if cint(row.months) < 1:
                frappe.throw(_("Row {0}: a ship takes one month at least.").format(row.idx))
        self.own_power_cpr = cstr(self.own_power_cpr).strip()
        fbr_steel_statement.calculate(self, self.get_doc_before_save())
        self.to_check = "\n".join(fbr_steel_statement.get_notes(self))

    def before_submit(self):
        """Without these the tax on the minimum production would be zero."""
        if (steel := fbr_steel_statement.get_steel(self)) and not steel["A"]["Total"]:
            frappe.throw(_("Enter the units that the meters have counted in this month."))
        has_values = any(flt(self.get(field)) for field in fbr_steel_statement.MINIMUM_VALUES)
        if (steel or self.ships) and not has_values:
            frappe.throw(_("Enter the Retail Price of Steel Bars, or the minimum values."))

    def before_update_after_submit(self):
        self.own_power_cpr = cstr(self.own_power_cpr).strip()

    def on_update_after_submit(self):
        """The CPR No is entered as soon as the tax is paid, and that is often later."""
        self.db_set("to_check", "\n".join(fbr_steel_statement.get_notes(self)), update_modified=False)

    def get_fingerprint(self):
        return fbr_steel_statement.get_fingerprint(self)
