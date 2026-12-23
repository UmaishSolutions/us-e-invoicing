# Copyright (c) 2027, Umaish Solutions and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class FBRQueue(Document):
    """An invoice on its way to FBR. The work is done in `api/fbr_queue.py`."""

    def autoname(self):
        # An invoice has one entry, however many people add it at the same time. No counter either:
        # every till of the site would have to wait for the others.
        self.name = f"{self.document_type}: {self.document_name}"

    def on_trash(self):
        if self.status == "Processing" and not frappe.flags.in_uninstall:
            frappe.throw(_("This invoice is being sent to FBR right now. Try again in a minute."))
