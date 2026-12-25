# Copyright (c) 2027, Umaish Solutions and contributors
# For license information, please see license.txt

import re

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.model.naming import append_number_if_name_exists
from frappe.utils import cstr, getdate

from fbr_e_invoicing.api.fbr_provisions import CODE_LENGTHS, FIELDS, get_name


class FBRProvision(Document):
    """What a schedule, an SRO or a section of the law says about certain goods, services or cases."""

    def autoname(self):
        name = get_name(self.schedule, self.serial_no)
        # The app may have it already, and somebody wants it in other words.
        self.name = append_number_if_name_exists(self.doctype, name)

    def validate(self):
        self.keep_what_comes_with_the_app()
        for fieldname in ("hs_codes", "likely_hs_codes"):
            self.set(fieldname, self.get_codes(fieldname))
        if self.valid_from and self.valid_until and getdate(self.valid_until) < getdate(self.valid_from):
            frappe.throw(_("Valid Until cannot be before Valid From."))

    def keep_what_comes_with_the_app(self):
        """Each update of the app would undo a change."""
        if self.is_new():
            self.shipped = 0
            return
        before = self.get_doc_before_save()
        self.shipped = before.shipped
        if before.shipped and any(self.has_value_changed(field) for field in FIELDS):
            frappe.throw(
                _(
                    "This provision comes with the app, which renews it with each update. Tick Do Not Suggest "
                    "and add one of your own with the text that you need."
                )
            )

    def get_codes(self, fieldname):
        """The HS Codes in one form: 31, 87.03, 8703.2323"""
        codes = []
        for part in re.findall(r"[^,;\s]+", cstr(self.get(fieldname))):
            digits = part.replace(".", "")
            if not digits.isdecimal() or len(digits) not in CODE_LENGTHS:
                frappe.throw(
                    _(
                        "{0}: {1} is not an HS Code. Write a chapter as 31, a heading as 87.03 and a code as "
                        "8703.2323, separated by commas."
                    ).format(frappe.bold(_(self.meta.get_label(fieldname))), frappe.bold(part))
                )
            codes.append(
                f"{digits[:4]}.{digits[4:]}" if len(digits) > 4 else ".".join(re.findall("..", digits))
            )
        return ", ".join(codes) or None

    def on_trash(self):
        if self.shipped:
            frappe.throw(
                _(
                    "This provision comes with the app, which would add it again. Tick Do Not Suggest if it "
                    "does not concern you."
                )
            )
