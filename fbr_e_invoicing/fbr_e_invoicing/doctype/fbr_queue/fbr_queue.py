# Copyright (c) 2027, Umaish Solutions and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class FBRQueue(Document):
    """An invoice on its way to FBR. The work is done in `api/fbr_queue.py`."""

    def on_trash(self):
        if self.status == "Processing" and not frappe.flags.in_uninstall:
            frappe.throw(_("This invoice is being sent to FBR right now. Try again in a minute."))
