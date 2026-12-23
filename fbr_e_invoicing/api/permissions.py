import frappe

# The roles that may open the workspace and the FBR Dashboard.
ROLES = {"Accounts Manager", "Accounts User", "System Manager"}


def check_app_permission():
    """Who sees this app on the apps screen."""
    return not ROLES.isdisjoint(frappe.get_roles())
