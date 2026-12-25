"""What the sales tax return and the statements for its annexes have in common: they are about one month
of a Company."""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import (
    add_days,
    flt,
    fmt_money,
    formatdate,
    get_first_day,
    get_last_day,
    getdate,
    nowdate,
)


class MonthlyDocument(Document):
    # What stands between the abbreviation of the Company and the month in its name
    KIND = ""

    def autoname(self):
        self.set_period()
        abbr = frappe.get_cached_value("Company", self.company, "abbr")
        self.name = f"{abbr}-{self.KIND}-{getdate(self.from_date):%Y-%m}"

    def set_period(self):
        self.from_date, self.to_date = get_first_day(self.from_date), get_last_day(self.from_date)

    def set_amended_from(self):
        """What follows a document that was cancelled is its revision, however it was begun."""
        self.amended_from = self.amended_from or frappe.db.get_value(
            self.doctype,
            {"company": self.company, "from_date": self.from_date, "docstatus": 2},
            order_by="creation desc",
        )

    def check_period(self):
        self.set_period()
        if getdate(self.from_date) > getdate(nowdate()):
            frappe.throw(_("This month has not begun yet."))
        filters = {"company": self.company, "from_date": self.from_date, "docstatus": ["<", 2]}
        if not self.is_new():
            # A new one has the same name as the one that is there.
            filters["name"] = ["!=", self.name]
        if other := frappe.db.get_value(self.doctype, filters):
            frappe.throw(
                _("There is one for this month already: {0}. To revise it, cancel and amend it.").format(
                    frappe.utils.get_link_to_form(self.doctype, other)
                ),
                frappe.DuplicateEntryError,
            )

    def get_open_notes(self):
        return [_("The month is not over yet.")] if getdate(self.to_date) >= getdate(nowdate()) else []

    def get_fingerprint(self):
        """A text that changes as soon as a document is added or cancelled that has to do with the month."""
        raise NotImplementedError

    def is_outdated(self):
        """Whether that has happened since it was calculated."""
        if self.docstatus == 2 or not self.fingerprint:
            return False
        return self.fingerprint != self.get_fingerprint()

    def get_period_text(self):
        return formatdate(self.to_date, "MMMM yyyy")

    def format_amount(self, amount):
        return fmt_money(flt(amount, 2), currency=self.currency)


def get_previous(doctype, company, from_date, *fields):
    """The last submitted one before this month"""
    return frappe.db.get_value(
        doctype,
        {"company": company, "docstatus": 1, "from_date": ["<", from_date]},
        ["name", "to_date", *fields],
        order_by="from_date desc",
        as_dict=True,
    )


def is_next_month(previous, from_date):
    return bool(previous) and getdate(add_days(previous.to_date, 1)) == getdate(from_date)


def get_statement(doctype, company, from_date, docstatus=1):
    """The one of this month, with its rows"""
    name = frappe.db.get_value(
        doctype, {"company": company, "from_date": get_first_day(from_date), "docstatus": docstatus}
    )
    return name and frappe.get_doc(doctype, name)
