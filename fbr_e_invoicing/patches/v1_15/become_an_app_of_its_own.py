import frappe

OLD_SIDEBAR, SIDEBAR = "Pak Compliance", "FBR E-Invoicing"
OLD_LOGO = "/assets/fbr_e_invoicing/icon.png"


def execute():
    """The app has left ERPNext's rail for one of its own, with a sidebar for each of its modules."""
    move_sidebar()
    renew_logo()


def move_sidebar():
    """The old sidebar becomes the first of the new ones, with what people have rearranged in it."""
    if not frappe.db.table_exists("Sidebar"):
        return  # the first releases of version 16
    if frappe.db.exists("Sidebar", {"name": OLD_SIDEBAR, "app": "fbr_e_invoicing"}) and frappe.db.exists(
        "Sidebar", SIDEBAR
    ):
        frappe.rename_doc(
            "Sidebar", OLD_SIDEBAR, SIDEBAR, merge=True, force=True, rebuild_search=False, show_alert=False
        )


def renew_logo():
    """Frappe writes the logo into the icon once, when the app is installed."""
    logo = frappe.get_hooks("add_to_apps_screen", app_name="fbr_e_invoicing")[0]["logo"]
    icons = {"app": "fbr_e_invoicing", "logo_url": OLD_LOGO}
    if frappe.db.table_exists("Desktop Icon"):
        frappe.db.set_value("Desktop Icon", icons, "logo_url", logo)
