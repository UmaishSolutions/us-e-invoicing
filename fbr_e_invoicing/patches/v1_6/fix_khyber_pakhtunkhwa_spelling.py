import frappe

OLD = "KYBER PAKHTUNKHWA"
NEW = "KHYBER PAKHTUNKHWA"


def execute():
    """Rename the misspelled province; every document linking to it follows."""
    for doctype in ("Province", "Tax Category"):
        if frappe.db.exists(doctype, OLD):
            frappe.rename_doc(
                doctype, OLD, NEW, force=True, merge=bool(frappe.db.exists(doctype, NEW))
            )
    if frappe.db.exists("Tax Category", NEW):
        frappe.db.set_value("Tax Category", NEW, "title", NEW)
