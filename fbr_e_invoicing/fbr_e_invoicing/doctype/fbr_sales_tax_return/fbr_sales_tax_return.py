# Copyright (c) 2027, Umaish Solutions and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import (
    cint,
    cstr,
    flt,
    formatdate,
    get_first_day,
    get_last_day,
    getdate,
    now_datetime,
    nowdate,
)

from fbr_e_invoicing.api import fbr_return
from fbr_e_invoicing.api.fbr_dashboard import RETURN
from fbr_e_invoicing.api.fbr_deadlines import (
    SALES_DATA,
    SALES_TAX_PAYMENT,
    SALES_TAX_RETURN,
    mark_done,
)

# What usually stays the same from month to month.
KEPT_FIELDS = ("claim_service_tax", "no_input_tax_limit", "input_tax_limit", "payable_account")


class FBRSalesTaxReturn(Document):
    """The figures of a monthly sales tax return, form STR-7. It is filed on FBR's portal."""

    def onload(self):
        self.set_onload("is_outdated", self.is_outdated())
        entry = fbr_return.get_journal_entry(self.name)
        self.set_onload("journal_entry", entry)
        # A month with nothing but credit to carry forward has no entry.
        can_book = self.docstatus == 1 and not entry and bool(fbr_return.get_booking(self))
        self.set_onload("can_book", can_book)

    def autoname(self):
        self.set_period()
        abbr = frappe.get_cached_value("Company", self.company, "abbr")
        self.name = f"{abbr}-Return-{getdate(self.from_date):%Y-%m}"

    def set_period(self):
        self.from_date, self.to_date = get_first_day(self.from_date), get_last_day(self.from_date)

    def before_insert(self):
        self.set_period()
        # What follows a return that was cancelled is its revision, however it was begun.
        self.amended_from = self.amended_from or frappe.db.get_value(
            RETURN,
            {"company": self.company, "from_date": self.from_date, "docstatus": 2},
            order_by="creation desc",
        )
        if self.amended_from:
            self.take_over(frappe.get_doc(RETURN, self.amended_from), ("credit_brought_forward",))
            self.set_already_paid()
        elif previous := fbr_return.get_previous(self):
            previous = frappe.get_doc(RETURN, previous.name)
            self.take_over(previous)
            if self.follows(previous) and not flt(self.credit_brought_forward):
                self.credit_brought_forward = previous.credit_carried_forward

    def take_over(self, other, more_fields=()):
        """What nobody has entered yet."""
        for fieldname in (*KEPT_FIELDS, *more_fields):
            field = self.meta.get_field(fieldname)
            value, default = self.get(fieldname), field.default
            if not value or (field.fieldtype == "Percent" and flt(value) == flt(default)):
                self.set(fieldname, other.get(fieldname))

    def set_already_paid(self):
        """A return that was revised before was paid in parts."""
        if flt(self.already_paid):
            return
        before = frappe.get_doc(RETURN, self.amended_from)
        self.already_paid = flt(before.already_paid) + (
            max(flt(before.balance_payable), 0) if before.paid_on else 0
        )

    def follows(self, previous):
        return get_first_day(previous.to_date, 0, 1) == getdate(self.from_date)

    def validate(self):
        self.set_period()
        if getdate(self.from_date) > getdate(nowdate()):
            frappe.throw(_("This month has not begun yet."))
        if not 0 <= flt(self.input_tax_limit) <= 100:
            frappe.throw(_("The Limit on Input Tax is a percentage."))
        self.check_others()
        self.check_account()
        self.currency = frappe.get_cached_value("Company", self.company, "default_currency")
        for row in self.adjustments:
            row.description = fbr_return.DESCRIPTIONS.get(row.row)
        before = self.get_doc_before_save()
        fbr_return.calculate_return(self)
        self.add_notes()
        self.calculated_on = now_datetime()
        self.fingerprint = fbr_return.get_fingerprint(self)
        if self.docstatus == 1 and before:
            self.check_figures(before)

    def check_others(self):
        filters = {
            "name": ["!=", cstr(self.name)],
            "company": self.company,
            "from_date": self.from_date,
            "docstatus": ["<", 2],
        }
        if other := frappe.db.get_value(RETURN, filters):
            frappe.throw(
                _("There is a return for this month already: {0}. To revise it, cancel and amend it.").format(
                    frappe.utils.get_link_to_form(RETURN, other)
                ),
                frappe.DuplicateEntryError,
            )

    def check_account(self):
        if not self.payable_account:
            return
        account = frappe.get_cached_value(
            "Account", self.payable_account, ["company", "is_group"], as_dict=True
        )
        if account.company != self.company or cint(account.is_group):
            frappe.throw(_("The Payable Account has to be an account of the Company, not a group."))

    def add_notes(self):
        notes = []
        if getdate(self.to_date) >= getdate(nowdate()):
            notes.append(_("The month is not over yet."))
        previous = fbr_return.get_previous(self)
        if previous and self.follows(previous):
            if abs(flt(self.credit_brought_forward) - flt(previous.credit_carried_forward)) >= 0.01:
                notes.append(
                    _(
                        "The return of the month before carries forward {0}, but Credit Brought Forward is {1}."
                    ).format(
                        *(
                            frappe.utils.fmt_money(amount, currency=self.currency)
                            for amount in (previous.credit_carried_forward, self.credit_brought_forward)
                        )
                    )
                )
        elif not flt(self.credit_brought_forward):
            notes.append(
                _(
                    "The return of the month before is missing here, or not submitted. If it leaves you a "
                    "credit, enter it as Credit Brought Forward."
                )
            )
        self.to_check = "\n".join([*notes, *(self.to_check or "").splitlines()])

    def check_figures(self, before):
        """Nobody should submit figures that they have not seen."""
        for fieldname in ("balance_payable", "credit_carried_forward"):
            if abs(flt(self.get(fieldname)) - flt(before.get(fieldname))) >= 0.01:
                frappe.throw(
                    _(
                        "The invoices have changed since the return was calculated. Use Calculate Again first."
                    ),
                    title=_("Figures Have Changed"),
                )

    def before_update_after_submit(self):
        self.check_account()
        for fieldname in ("filed_on", "paid_on"):
            if self.get(fieldname) and getdate(self.get(fieldname)) > getdate(nowdate()):
                label = _(self.meta.get_label(fieldname))
                frappe.throw(_("{0} cannot be in the future.").format(label))
        self.cpr_no = cstr(self.cpr_no).strip()

    def on_update_after_submit(self):
        """The list of Tax Deadlines knows it as well."""
        if self.filed_on:
            for obligation in (SALES_DATA, SALES_TAX_RETURN):
                mark_done(self.company, obligation, self.to_date, done_on=self.filed_on)
        if self.paid_on:
            mark_done(
                self.company,
                SALES_TAX_PAYMENT,
                self.to_date,
                done_on=self.paid_on,
                reference_no=self.cpr_no,
                amount=max(flt(self.balance_payable), 0),
            )

    def before_cancel(self):
        if entry := fbr_return.get_journal_entry(self.name):
            frappe.throw(
                _("Cancel its Journal Entry first: {0}").format(
                    frappe.utils.get_link_to_form("Journal Entry", entry)
                )
            )

    def is_outdated(self):
        """Whether invoices of the month were added or cancelled since it was calculated."""
        if self.docstatus == 2 or not self.fingerprint:
            return False
        return self.fingerprint != fbr_return.get_fingerprint(self)

    def get_heading(self):
        return _("Sales Tax Return (Revised)") if self.amended_from else _("Sales Tax Return")

    def get_period_text(self):
        return formatdate(self.to_date, "MMMM yyyy")

    def get_print_details(self):
        return [
            self.get_heading(),
            (_("Reference"), self.name),
            (_("Period"), self.get_period_text()),
            (_("Output Tax"), f"{self.currency} {flt(self.output_tax):,.2f}"),
            (_("To Pay"), f"{self.currency} {flt(self.balance_payable):,.2f}"),
            (_("Credit Carried Forward"), f"{self.currency} {flt(self.credit_carried_forward):,.2f}"),
        ]
