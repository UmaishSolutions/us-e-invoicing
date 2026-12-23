"""Who may see what. Frappe loads this file with every page, so it needs nothing of this app."""

import frappe
from frappe.utils import cstr

# The roles that may open the workspace and the FBR Dashboard.
ROLES = {"Accounts Manager", "Accounts User", "System Manager"}
CERTIFICATE_FIELD = "custom_fbr_signing_certificate"
CERTIFICATE_TYPES = (".p12", ".pfx")


def check_app_permission():
    """Who sees this app on the apps screen."""
    return not ROLES.isdisjoint(frappe.get_roles())


def may_open_file(doc, ptype=None, user=None, debug=False):
    """`has_permission` of File. Most employees may read the Company, and with it whatever is
    attached to it. The signing certificate has a private key: only who may change the Company gets
    it."""
    if doc.attached_to_doctype != "Company" or not doc.attached_to_name:
        return True
    if not cstr(doc.file_url).lower().endswith(CERTIFICATE_TYPES) and doc.file_url != frappe.db.get_value(
        "Company", doc.attached_to_name, CERTIFICATE_FIELD
    ):
        return True
    return bool(frappe.has_permission("Company", "write", doc=doc.attached_to_name, user=user))


class ProtectedFile:
    """Extends File: a download only asks the document itself."""

    def is_downloadable(self):
        return may_open_file(self) and super().is_downloadable()
