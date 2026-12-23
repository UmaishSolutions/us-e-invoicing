import frappe

RESULT_FIELDS = (
    "custom_fbr_invoice_number",
    "custom_fbr_datetime",
    "custom_fbr_status",
    "custom_fbr_response",
)


def execute():
    """Stop FBR results from being copied to duplicated, amended or returned invoices.

    Fields created by the v1_2 patch are system generated, so the customization
    sync skips them and they have to be updated here.
    """
    for doctype in ("Sales Invoice", "POS Invoice"):
        frappe.db.set_value(
            "Custom Field",
            {"dt": doctype, "fieldname": ["in", RESULT_FIELDS]},
            {"no_copy": 1, "read_only": 1},
        )
        frappe.db.set_value(
            "Custom Field", {"dt": doctype, "fieldname": "custom_province"}, "reqd", 0
        )
        frappe.clear_cache(doctype=doctype)
