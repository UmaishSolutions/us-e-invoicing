import re

import frappe
from frappe.query_builder.functions import Length, Max

# Long enough for all of them, and the least that Frappe reserves.
LENGTH = 64
FIELDS = {
    "Company": (
        "custom_fbr_mode",
        "custom_fbr_sales_invoice_posting",
        "custom_fbr_return_posting",
        "custom_fbr_sales_taxes",
        "custom_fbr_strn",
        "custom_fbr_software_registration_no",
        "custom_fbr_print_color",
        "custom_fbr_failure_reports",
    ),
    "Purchase Invoice": ("custom_fbr_invoice_number", "custom_fbr_note_reason"),
}


def execute():
    """A row of a table may have 65,535 bytes in MariaDB. ERPNext uses most of them on some tables, and
    each field reserves 562, even if it is empty. The new fields of version 1.16 only fit everywhere
    if the older ones of this app take less. Frappe adds fields before it shortens others, so this has
    to happen first."""
    if frappe.db.db_type != "mariadb":
        return
    for doctype, fieldnames in FIELDS.items():
        for fieldname in fieldnames:
            shorten(doctype, fieldname)
        frappe.clear_cache(doctype=doctype)


def shorten(doctype, fieldname):
    if not frappe.db.has_column(doctype, fieldname):
        return
    current = re.fullmatch(r"varchar\((\d+)\)", frappe.db.get_column_type(doctype, fieldname))
    if not current or int(current[1]) <= LENGTH:
        return
    table = frappe.qb.DocType(doctype)
    longest = frappe.qb.from_(table).select(Max(Length(table[fieldname]))).run()[0][0]
    if (longest or 0) > LENGTH:
        return  # nothing is cut off
    # `migrate` brings back the default of the field, when it compares it with the table.
    frappe.db.change_column_type(doctype, fieldname, f"varchar({LENGTH})", nullable=True)
    frappe.db.set_value("Custom Field", {"dt": doctype, "fieldname": fieldname}, "length", LENGTH)
