# Copyright (c) 2027, Umaish Solutions and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt, format_date, getdate, now_datetime, nowdate

from fbr_e_invoicing.api import fbr_closing
from fbr_e_invoicing.utils import is_live


class FBRClosing(Document):
    """Closing of a day, week or month (rule 150R(4)(f)). Final once submitted."""

    def autoname(self):
        self.set_period()
        abbr = frappe.get_cached_value("Company", self.company, "abbr")
        self.name = f"{abbr}-{self.period_type}-{self.from_date}"

    def set_period(self):
        self.from_date, self.to_date = fbr_closing.get_period(self.period_type, self.from_date)

    def validate(self):
        self.set_period()
        if not is_live(self.company):
            frappe.throw(_("Closings are for Companies that report to FBR in Production mode."))
        if getdate(self.to_date) >= getdate(nowdate()):
            frappe.throw(_("This period is not over yet."))
        # Company and period cannot change once saved, so only a new one can be a duplicate.
        if self.is_new() and (
            existing := frappe.db.exists(
                "FBR Closing",
                {
                    "company": self.company,
                    "period_type": self.period_type,
                    "from_date": self.from_date,
                },
            )
        ):
            frappe.throw(_("This period was already closed: {0}").format(existing))

        self.currency = frappe.get_cached_value("Company", self.company, "default_currency")
        self.closed_on = now_datetime()
        self.previous_closing = frappe.db.get_value(
            "FBR Closing",
            {
                "company": self.company,
                "period_type": self.period_type,
                "from_date": ["<", self.from_date],
                "docstatus": 1,
            },
            order_by="from_date desc",
        )
        self.flags.problems = fbr_closing.calculate_closing(self)

    def on_submit(self):
        fbr_closing.log_problems(self, self.flags.problems or [])

    def before_cancel(self):
        frappe.throw(_("A closing is final and cannot be cancelled."))

    def get_heading(self):
        return {
            "Day": _("Daily Closing"),
            "Week": _("Weekly Closing"),
            "Month": _("Monthly Closing"),
        }[self.period_type]

    def get_period_text(self):
        first, last = format_date(self.from_date), format_date(self.to_date)
        return first if first == last else f"{first} - {last}"

    def get_print_details(self):
        return [
            self.get_heading(),
            (_("Reference"), self.name),
            (_("Period"), self.get_period_text()),
            (_("Result"), _(self.result)),
            (_("Invoices"), f"{cint(self.invoice_count):,}"),
            (_("Accepted by FBR"), f"{cint(self.accepted_count):,}"),
            (_("Value"), f"{self.currency} {flt(self.value):,.2f}"),
            (_("Tax"), f"{self.currency} {flt(self.tax):,.2f}"),
        ]

    @frappe.whitelist()
    def verify_records(self):
        """Compare the records in FBR Logs with the seals of the days in this period."""
        self.check_permission("read")
        problems = []
        for row in frappe.get_all(
            "FBR Closing",
            filters={
                "company": self.company,
                "period_type": fbr_closing.DAY,
                "docstatus": 1,
                "from_date": ["between", [self.from_date, self.to_date]],
            },
            fields=["name", "from_date"],
            order_by="from_date",
        ):
            problems += [
                (fbr_closing.TAMPERING, row.from_date, text) for text in fbr_closing.verify_day(row.name)
            ]
        fbr_closing.log_problems(self, problems)
        return [text for _type, _date, text in problems]
