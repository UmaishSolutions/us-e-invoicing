# Copyright (c) 2025, osama.ahmed@deliverydevs.com and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_years, get_last_day, getdate, nowdate

# Rule 150S of the Sales Tax Rules: electronic invoices are kept for six years, in the
# form they were transmitted (rule 150T).
RETENTION_YEARS = 6
RETAINED_STATUSES = ("Success", "Cancelled", "Edited")


class FBRLogs(Document):
	def validate(self):
		if not self.is_new():
			frappe.throw(_("FBR Logs are a record of what was sent to FBR and cannot be changed."))

	def on_trash(self):
		if self.status not in RETAINED_STATUSES or not self.fbr_invoice_number:
			return
		keep_until = add_years(get_last_day(self.submitted_at or self.creation), RETENTION_YEARS)
		if getdate(nowdate()) <= getdate(keep_until):
			frappe.throw(
				_("This record of an FBR invoice has to be kept until {0}.").format(
					frappe.format(keep_until, "Date")
				)
			)
