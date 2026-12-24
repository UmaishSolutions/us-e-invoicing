# Copyright (c) 2027, Umaish Solutions and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cstr, format_datetime, get_datetime, now_datetime

from fbr_e_invoicing.api import fbr_incident


class FBRIncident(Document):
    """A failure of the invoicing system, and its report to FBR (rules 150R(6), 150XA)."""

    def validate(self):
        started_on = get_datetime(self.started_on)
        if started_on > now_datetime():
            frappe.throw(_("Started On cannot be in the future."))
        if self.restored_on and get_datetime(self.restored_on) < started_on:
            frappe.throw(_("Working Again Since cannot be before Started On."))
        if self.outlet and self.company != frappe.db.get_value("FBR Outlet", self.outlet, "company"):
            frappe.throw(_("Outlet {0} belongs to another Company.").format(self.outlet))
        self.report_by = fbr_incident.get_report_deadline(started_on)

    def on_trash(self):
        if self.detected_automatically or self.status != fbr_incident.OPEN:
            frappe.throw(_("Incidents are a log that FBR can ask for and cannot be deleted."))

    def get_print_details(self):
        return [
            _("Report under rule 150XA"),
            (_("Reference"), self.name),
            (_("Type"), _(self.incident_type)),
            (_("Outlet"), self.outlet),
            (_("Started On"), format_datetime(self.started_on)),
            (
                _("Working Again Since"),
                format_datetime(self.restored_on) if self.restored_on else _("Not yet"),
            ),
        ]

    def get_software_registration_no(self):
        if self.outlet:
            return frappe.get_cached_doc("FBR Outlet", self.outlet).get_software_registration_no()
        return frappe.get_cached_value("Company", self.company, "custom_fbr_software_registration_no")

    def get_affected_invoices(self):
        return fbr_incident.get_affected_invoices(self)

    @frappe.whitelist()
    def send_report(self):
        self.check_permission("write")
        fbr_incident.send_report(self)

    @frappe.whitelist()
    def mark_as_reported(
        self,
        reported_through: str,
        reported_on: str,
        reported_to: str | None = None,
        report_reference: str | None = None,
    ):
        """The report was made outside ERPNext, for example in PRAL's support portal."""
        self.check_permission("write")
        reported_on = get_datetime(reported_on)
        if not get_datetime(self.started_on) <= reported_on <= now_datetime():
            frappe.throw(_("Reported On must be between Started On and now."))
        self.update(
            {
                "status": fbr_incident.REPORTED,
                "reported_through": reported_through,
                "reported_on": reported_on,
                "reported_to": cstr(reported_to),
                "report_reference": cstr(report_reference),
                "no_report_reason": "",
            }
        )
        self.save()

    @frappe.whitelist()
    def set_no_report_needed(self, reason: str):
        self.check_permission("write")
        if self.status == fbr_incident.REPORTED:
            frappe.throw(_("This incident was already reported."))
        if not cstr(reason).strip():
            frappe.throw(_("A reason is required."))
        self.update({"status": fbr_incident.NO_REPORT_NEEDED, "no_report_reason": cstr(reason).strip()})
        self.save()
