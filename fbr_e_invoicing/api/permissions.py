"""Who may see what. Frappe loads this file with every page, so it needs nothing of this app."""

import frappe
from frappe.utils import cstr

MODULE = "FBR E-Invoicing"
# The roles that may open the workspace and the FBR Dashboard.
ROLES = {"Accounts Manager", "Accounts User", "System Manager"}
CERTIFICATE_FIELD = "custom_fbr_signing_certificate"
SIGNATURE_FIELD = "custom_fbr_signature_image"
# With these files somebody else could sign for the Company.
PROTECTED_FIELDS = (CERTIFICATE_FIELD, SIGNATURE_FIELD)
CERTIFICATE_TYPES = (".p12", ".pfx")


def check_app_permission():
    """Who may work with this app."""
    return not ROLES.isdisjoint(frappe.get_roles())


def is_on_apps_screen():
    """Who sees this app on the desk. An administrator can hide it from somebody by blocking its
    module. That takes no rights away, so nothing else may ask this."""
    if not check_app_permission():
        return False
    return MODULE not in frappe.get_cached_doc("User", frappe.session.user).get_blocked_modules()


def may_open_file(doc, ptype=None, user=None, debug=False):
    """`has_permission` of File. Most employees may read the Company, and with it whatever is
    attached to it. The signing certificate and the picture of the signature are only for those who
    may change the Company. The picture is part of what is printed."""
    if doc.attached_to_doctype != "Company" or not doc.attached_to_name:
        return True
    if not cstr(doc.file_url).lower().endswith(CERTIFICATE_TYPES):
        # Between an update and `migrate`, a field may not be there yet.
        fields = [field for field in PROTECTED_FIELDS if frappe.get_meta("Company").has_field(field)]
        protected = fields and frappe.db.get_value("Company", doc.attached_to_name, fields)
        if doc.file_url not in (protected or ()):
            return True
    return bool(frappe.has_permission("Company", "write", doc=doc.attached_to_name, user=user))


class ProtectedFile:
    """Extends File: a download only asks the document itself."""

    def is_downloadable(self):
        return may_open_file(self) and super().is_downloadable()
