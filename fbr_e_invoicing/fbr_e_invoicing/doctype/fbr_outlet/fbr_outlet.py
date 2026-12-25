# Copyright (c) 2027, Umaish Solutions and contributors
# For license information, please see license.txt

import re

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, cstr

# "at least one month", rule 150R(8) of the Sales Tax Rules
MIN_RECORDING_DAYS = 31


def get_outlet(doc):
    """The FBR Outlet where an invoice was made, by its POS Profile."""
    name = doc.get("pos_profile") and frappe.db.get_value(
        "FBR Outlet", {"pos_profile": doc.pos_profile, "company": doc.company}
    )
    return frappe.get_cached_doc("FBR Outlet", name) if name else None


class FBROutlet(Document):
    def validate(self):
        self.check_pos_profile()
        self.check_terminals()
        to_do = self.get_to_do()
        self.to_do = "\n".join(to_do)
        self.status = "Action Needed" if to_do else "Ready"

    def check_pos_profile(self):
        if not self.pos_profile:
            return
        if frappe.db.get_value("POS Profile", self.pos_profile, "company") != self.company:
            frappe.throw(_("POS Profile {0} belongs to another Company.").format(self.pos_profile))
        other = frappe.db.get_value(
            "FBR Outlet", {"pos_profile": self.pos_profile, "name": ["!=", self.name]}
        )
        if other:
            frappe.throw(_("{0} already has this POS Profile.").format(frappe.bold(other)))

    def check_terminals(self):
        for row in self.get("terminals"):
            digits = re.sub(r"[\s:.-]", "", cstr(row.mac_address)).upper()
            if digits and not re.fullmatch(r"[0-9A-F]{12}", digits):
                frappe.throw(
                    _("Row {0}: a MAC Address has 12 digits, for example 00:1A:2B:3C:4D:5E.").format(row.idx)
                )
            row.mac_address = ":".join(re.findall("..", digits))

    def get_software_registration_no(self):
        return self.software_registration_no or frappe.get_cached_value(
            "Company", self.company, "custom_fbr_software_registration_no"
        )

    def get_print_details(self):
        return [
            _("Integrated with FBR"),
            (_("Outlet"), self.outlet_name),
            (_("Address"), self.address),
            (_("Software Registration No"), self.get_software_registration_no()),
        ]

    def get_to_do(self):
        to_do = []
        if not self.get_software_registration_no():
            to_do.append(_("Enter the Software Registration No here or on the Company."))
        if not self.signboard_displayed:
            to_do.append(_("Print the signboard and put it on display."))
        if self.camera_required:
            if not self.camera_installed:
                to_do.append(_("Install a camera that covers the point of sale."))
            if cint(self.recording_days) < MIN_RECORDING_DAYS:
                to_do.append(
                    _("Keep recordings for at least one month ({0} days).").format(MIN_RECORDING_DAYS)
                )
        return to_do
