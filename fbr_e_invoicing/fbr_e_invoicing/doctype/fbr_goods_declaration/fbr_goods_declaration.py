# Copyright (c) 2027, Umaish Solutions and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, cstr, flt, get_link_to_form, getdate, nowdate

from fbr_e_invoicing.api.fbr_customs import (
    ACCOUNTS,
    DECLARATION,
    EXPORT,
    IMPORT,
    INVOICE_TYPES,
    get_journal_entry,
    get_receipts,
    set_accounts,
)
from fbr_e_invoicing.api.fbr_purchase import get_input_taxes

# {total: field of the rows}
TOTALS = {
    "total_value": "value",
    "total_short_shipped": "short_shipped",
    "total_duties": "customs_duties",
    "total_fed": "fed",
    "total_sales_tax": "sales_tax",
    "total_additional_sales_tax": "additional_sales_tax",
    "total_income_tax": "income_tax",
}
ONLY_IMPORT = (
    "customs_duties",
    "fed",
    "taxable_value",
    "sales_tax_rate",
    "sales_tax",
    "additional_sales_tax",
    "income_tax",
    "is_fixed_asset",
)


class FBRGoodsDeclaration(Document):
    """What the customs have cleared, as far as the sales tax return and the books need it."""

    def onload(self):
        if self.docstatus != 1 or self.direction != IMPORT:
            return
        self.set_onload("journal_entry", get_journal_entry(self.name))
        self.set_onload("has_receipts", bool(get_receipts(self)))

    def validate(self):
        self.set_dates()
        self.check_number()
        self.check_invoices()
        self.currency = frappe.get_cached_value("Company", self.company, "default_currency")
        for row in self.items:
            self.calculate(row)
        for total, fieldname in TOTALS.items():
            self.set(total, flt(sum(flt(row.get(fieldname)) for row in self.items), 2))
        if self.direction == EXPORT:
            self.update({"other_charges": 0, "cash_no": None, "cash_date": None})
            self.update(dict.fromkeys(("paid_from", *ACCOUNTS)))
        else:
            self.update({"consignment_no": None, "consignment_date": None})
        self.total_paid = flt(
            sum(
                flt(self.get(field))
                for field in (*TOTALS, "other_charges")
                if field not in ("total_value", "total_short_shipped")
            ),
            2,
        )
        set_accounts(self)
        self.check_accounts()

    def set_dates(self):
        self.gd_no = " ".join(cstr(self.gd_no).upper().split())
        self.posting_date = self.posting_date or self.cash_date or self.gd_date
        for fieldname in ("gd_date", "cash_date", "consignment_date", "posting_date"):
            if self.get(fieldname) and getdate(self.get(fieldname)) > getdate(nowdate()):
                label = _(self.meta.get_label(fieldname))
                frappe.throw(_("{0} cannot be in the future.").format(label))

    def check_number(self):
        """The tax of a declaration is claimed once. Its number alone does not tell: the customs begin again
        with the first one, so the date belongs to it."""
        others = frappe.get_all(
            DECLARATION,
            filters={
                "gd_no": self.gd_no,
                "company": self.company,
                "docstatus": ["<", 2],
                "name": ["!=", cstr(self.name)],
            },
            fields=["name", "gd_date"],
        )
        for other in others:
            link = get_link_to_form(DECLARATION, other.name)
            if getdate(other.gd_date) == getdate(self.gd_date):
                frappe.throw(
                    _("{0} is on another Goods Declaration already: {1}").format(self.gd_no, link),
                    frappe.DuplicateEntryError,
                )
            frappe.msgprint(
                _("Check the GD Date: {0} has the same number, but another date.").format(link),
                alert=True,
                indicator="orange",
            )

    def check_invoices(self):
        doctype = INVOICE_TYPES[self.direction]
        party = "supplier" if self.direction == IMPORT else "customer"
        for row in self.invoices:
            row.invoice_type = doctype
            invoice = frappe.db.get_value(
                doctype, row.invoice, ["company", "docstatus", f"{party}_name as party_name"], as_dict=True
            )
            if not invoice or invoice.company != self.company or invoice.docstatus == 2:
                frappe.throw(
                    _("Row {0}: choose an invoice of {1} that is not cancelled.").format(
                        row.idx, self.company
                    )
                )
            row.party_name = invoice.party_name
        names = [row.invoice for row in self.invoices]
        if self.direction == IMPORT and names and self.docstatus == 0:
            taxed = [name for name, taxes in get_input_taxes(names).items() if taxes.get("sales_tax")]
            if taxed:
                frappe.msgprint(
                    _(
                        "{0} has sales tax of its own. The return takes the tax from this declaration only: "
                        "take it off the invoice, or it stays in your books twice."
                    ).format(", ".join(get_link_to_form(doctype, name) for name in taxed)),
                    title=_("Sales Tax on Imports"),
                    indicator="orange",
                )

    def calculate(self, row):
        """The papers of the customs count. A rate only saves typing the amount."""
        row.currency = self.currency
        if self.direction == EXPORT:
            row.update(dict.fromkeys(ONLY_IMPORT, 0))
            if flt(row.short_shipped) > flt(row.value):
                frappe.throw(_("Row {0}: more than was declared cannot be missing.").format(row.idx))
            return
        row.short_shipped = 0
        row.taxable_value = flt(flt(row.value) + flt(row.customs_duties) + flt(row.fed), 2)
        if flt(row.sales_tax_rate) and not flt(row.sales_tax):
            row.sales_tax = flt(row.taxable_value * flt(row.sales_tax_rate) / 100, 2)

    def check_accounts(self):
        for fieldname in ("paid_from", *ACCOUNTS):
            if not self.get(fieldname):
                continue
            label = _(self.meta.get_label(fieldname))
            company, is_group, currency = frappe.get_cached_value(
                "Account", self.get(fieldname), ["company", "is_group", "account_currency"]
            )
            if company != self.company or cint(is_group):
                frappe.throw(_("{0} has to be an account of the Company, not a group.").format(label))
            if currency and currency != self.currency:
                # The customs are paid in rupees, and the amounts would be booked as if they were dollars.
                frappe.throw(_("{0} has to be an account in {1}.").format(label, self.currency))

    def before_update_after_submit(self):
        self.check_accounts()

    def before_cancel(self):
        if entry := get_journal_entry(self.name):
            frappe.throw(
                _("Cancel its Journal Entry first: {0}").format(get_link_to_form("Journal Entry", entry))
            )
