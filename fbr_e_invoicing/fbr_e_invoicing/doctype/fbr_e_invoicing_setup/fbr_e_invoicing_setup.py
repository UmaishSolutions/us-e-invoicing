# Copyright (c) 2027, Umaish Solutions and contributors
# For license information, please see license.txt

from frappe.model.document import Document

from fbr_e_invoicing.utils import get_copy_message, is_copy


class FBREInvoicingSetup(Document):
    def onload(self):
        self.set_onload("copy_message", get_copy_message() if is_copy() else "")
