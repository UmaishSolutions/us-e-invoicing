# Copyright (c) 2027, Umaish Solutions and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document

from fbr_e_invoicing.api.fbr_client import UNCONFIRMED


class FBRQueue(Document):
    """An invoice on its way to FBR. The work is done in `api/fbr_queue.py`."""

    def autoname(self):
        # An invoice has one entry, however many people add it at the same time. No counter either:
        # every till of the site would have to wait for the others.
        self.name = f"{self.document_type}: {self.document_name}"

    def on_trash(self):
        if frappe.flags.in_uninstall:
            return
        if self.status == "Processing":
            frappe.throw(_("This invoice is being sent to FBR right now. Try again in a minute."))
        if self.failure_type == UNCONFIRMED:
            # Without the entry nobody would be warned before the invoice is sent a second time.
            frappe.throw(
                _(
                    "FBR may have the invoice {0}. Look it up in IRIS, then use Record FBR Invoice Number or "
                    "Not in IRIS on its entry in the FBR Queue."
                ).format(self.document_name)
            )
