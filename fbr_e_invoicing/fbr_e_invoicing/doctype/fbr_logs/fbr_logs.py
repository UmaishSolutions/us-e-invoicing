# Copyright (c) 2027, Umaish Solutions and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_years, cint, get_first_day, get_last_day, getdate, nowdate

from fbr_e_invoicing.api.fbr_encryption import (
    ENCRYPTED_FIELDS,
    UnreadableRecordError,
    decrypt_text,
    encrypt_text,
)
from fbr_e_invoicing.api.fbr_status import SUPPORTED_DOCTYPES

# Rule 150S of the Sales Tax Rules: electronic invoices are kept for six years, in the
# form they were transmitted (rule 150T).
RETENTION_YEARS = 6
RETAINED_STATUSES = ("Success", "Cancelled", "Edited")
RETAINED_DOCTYPES = {"FBR Logs", "FBR Closing", "FBR Stock Transfer Note", *SUPPORTED_DOCTYPES}


class FBRLogs(Document):
    """What was sent to FBR and what it answered: encrypted in the database, readable here."""

    def load_from_db(self):
        result = super().load_from_db()
        for fieldname in ENCRYPTED_FIELDS:
            try:
                self.set(fieldname, decrypt_text(self.get(fieldname)))
            except UnreadableRecordError:
                # Leave the encrypted text. The form and the closings point it out.
                pass
        return result

    def db_insert(self, *args, **kwargs):
        readable = {fieldname: self.get(fieldname) for fieldname in ENCRYPTED_FIELDS}
        self.encrypt()
        try:
            return super().db_insert(*args, **kwargs)
        finally:
            self.update(readable)

    def encrypt(self):
        try:
            self.update({fieldname: encrypt_text(self.get(fieldname)) for fieldname in ENCRYPTED_FIELDS})
        except Exception:
            # FBR may have recorded this invoice. An unencrypted record is better than none.
            frappe.clear_last_message()
            frappe.log_error(title="FBR Logs: record not encrypted", message=frappe.get_traceback())

    def validate(self):
        if not self.is_new():
            frappe.throw(_("FBR Logs are a record of what was sent to FBR and cannot be changed."))

    def on_trash(self):
        # Tests can go: nobody has to keep what only FBR's test system has accepted.
        if self.status in RETAINED_STATUSES and self.fbr_invoice_number and not cint(self.sandbox):
            keep_until = add_years(get_last_day(self.submitted_at or self.creation), RETENTION_YEARS)
            if getdate(nowdate()) <= getdate(keep_until):
                frappe.throw(
                    _("This record of an FBR invoice has to be kept until {0}.").format(
                        frappe.format(keep_until, "Date")
                    )
                )
        # Frappe keeps a copy of what is deleted.
        self.encrypt()


def protect_from_bulk_deletion(doc, method=None):
    """`before_submit` of Transaction Deletion Record, which never asks the documents themselves."""
    if chosen := {row.doctype_name for row in doc.get("doctypes_to_delete") or []}:
        affected = RETAINED_DOCTYPES & chosen
    else:
        # ERPNext 16.0 has no list of what is deleted, only of what is not.
        affected = RETAINED_DOCTYPES - {row.doctype_name for row in doc.doctypes_to_be_ignored}
    if not affected:
        return
    count = frappe.db.count(
        "FBR Logs",
        {
            "company": doc.company,
            "status": "Success",
            "fbr_invoice_number": ["is", "set"],
            "sandbox": 0,
            "submitted_at": [">=", get_first_day(add_years(nowdate(), -RETENTION_YEARS))],
        },
    )
    if count:
        frappe.throw(
            _(
                "FBR has accepted {0} invoices of {1}. Invoices and their records have to be kept for "
                "{2} years (rule 150S of the Sales Tax Rules), so these cannot be deleted: {3}."
            ).format(count, doc.company, RETENTION_YEARS, ", ".join(sorted(_(name) for name in affected))),
            title=_("Records of FBR Invoices"),
        )
