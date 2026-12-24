# Copyright (c) 2027, Umaish Solutions and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt, format_date, get_link_to_form, getdate, money_in_words, nowdate

from fbr_e_invoicing.api.fbr_withholding import CERTIFICATE, fill_certificate, get_overlap


class FBRWithholdingCertificate(Document):
    """Certificate of collection or deduction of tax: section 164 of the Income Tax Ordinance, rule 42
    and Part VII of the second schedule to the Income Tax Rules."""

    def validate(self):
        if getdate(self.from_date) > getdate(self.to_date):
            frappe.throw(_("To cannot be before From."))
        if getdate(self.from_date) > getdate(nowdate()):
            frappe.throw(_("This period has not begun yet."))
        self.check_others()
        fill_certificate(self)
        if flt(self.tax) <= 0:
            frappe.throw(
                _("Nothing was withheld from {0} under section {1} in this period.").format(
                    frappe.bold(self.party_name or self.party), self.section
                )
            )
        self.set_signatory()

    def check_others(self):
        filters = get_overlap(self.company, self.from_date, self.to_date)
        filters.update(
            {
                "name": ["!=", self.name],
                "party_type": self.party_type,
                "party": self.party,
                "section": self.section,
            }
        )
        if other := frappe.db.get_value(CERTIFICATE, filters):
            frappe.throw(
                _("{0} is already about a part of this period.").format(get_link_to_form(CERTIFICATE, other))
            )

    def set_signatory(self):
        """As on the last certificate of the Company."""
        if self.signed_by or not self.is_new():
            return
        last = frappe.get_all(
            CERTIFICATE,
            filters={"company": self.company, "signed_by": ["is", "set"]},
            fields=["signed_by", "designation"],
            order_by="creation desc",
            limit=1,
        )
        if last:
            self.update(last[0])

    def before_submit(self):
        if flt(self.not_deposited) > 0:
            frappe.throw(
                _(
                    "The certificate confirms that the tax was deposited. Enter an FBR Tax Deposit for "
                    "the missing {0} first."
                ).format(self.get_formatted("not_deposited")),
                title=_("Tax Not Deposited"),
            )

    def get_period_text(self):
        return f"{format_date(self.from_date)} - {format_date(self.to_date)}"

    def get_words(self, fieldname):
        return money_in_words(self.get(fieldname), self.currency)

    def get_nature(self):
        """What the payments were for, each kind once."""
        return ", ".join(dict.fromkeys(row.description for row in self.details if row.description))

    def get_particulars(self):
        """The numbers of the documents. If there are many, the list below the certificate has them."""
        names = list(dict.fromkeys(row.document for row in self.details))
        return ", ".join(names) if len(names) <= 3 else _("{0} documents, listed below").format(len(names))

    def get_print_details(self):
        return [
            _("Certificate of Collection or Deduction of Tax"),
            (_("No"), self.name),
            (_("Date"), format_date(self.issued_on)),
            (_("Name"), self.party_name),
            (_("Section"), self.section),
            (_("Period"), self.get_period_text()),
            (_("Tax"), f"{self.currency} {flt(self.tax):,.2f}"),
        ]
