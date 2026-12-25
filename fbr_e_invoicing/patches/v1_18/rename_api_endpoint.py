import frappe

OLD_FIELD, FIELD = "custom_fbr_api_endpoint", "custom_fbr_integrator"


def execute():
    """The Company refers to its licensed integrator now, instead of having the address itself. On some
    sites its table has no room for one more field, so the new one takes the place of the old one. The
    addresses in it are taken care of once the new records exist: `create_integrators`."""
    if frappe.db.has_column("Company", OLD_FIELD) and not frappe.db.has_column("Company", FIELD):
        frappe.db.rename_column("Company", OLD_FIELD, FIELD)
        frappe.client_cache.delete_value("table_columns::tabCompany")
    frappe.delete_doc_if_exists("Custom Field", f"Company-{OLD_FIELD}", force=True)
    frappe.clear_cache(doctype="Company")
