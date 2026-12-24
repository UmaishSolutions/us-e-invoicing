"""Which print formats a site uses, and changing all of them at once."""

import frappe
from frappe import _
from frappe.utils import cstr

MODULE = "FBR E-Invoicing"
RECEIPT, SALES_RECEIPT = "FBR Receipt", "FBR Sales Receipt"
# A returned purchase has a print format as well, but it is not one for all purchases.
PRINT_FORMATS = {
    "Sales Invoice": "FBR Sales Invoice",
    "POS Invoice": RECEIPT,
    "Quotation": "Pak Quotation",
    "Sales Order": "Pak Sales Order",
    "Delivery Note": "Pak Delivery Challan",
    "Payment Entry": "Pak Payment Receipt",
    "Purchase Order": "Pak Purchase Order",
}


def get_till_doctype():
    """What the POS screen creates. ERPNext offers both."""
    return frappe.db.get_single_value("POS Settings", "invoice_type") or "POS Invoice"


def get_receipt_format():
    return SALES_RECEIPT if get_till_doctype() == "Sales Invoice" else RECEIPT


def get_default_format(doctype):
    return cstr(frappe.get_meta(doctype).default_print_format)


def shows_qr_code(print_format):
    """It is one of this app, or somebody has built the FBR Invoice Number into it."""
    content = print_format and frappe.db.get_value("Print Format", print_format, ["html", "format_data"])
    return any("fbr_" in cstr(text) for text in content or ())


def get_tills_without_qr_code(company=None):
    """[{name, company, print_format}] of the POS Profiles whose receipts lack FBR's QR code."""
    filters = {"disabled": 0}
    if company:
        filters["company"] = company
    profiles = frappe.get_all(
        "POS Profile", filters=filters, fields=["name", "company", "print_format"], order_by="name"
    )
    default = get_default_format(get_till_doctype())
    return [profile for profile in profiles if not shows_qr_code(profile.print_format or default)]


@frappe.whitelist()
def get_choices():
    """For the dialog: what each document is printed with now, and what this app has for it."""
    frappe.only_for("System Manager")
    return {
        "documents": [
            {"doctype": doctype, "now": get_default_format(doctype), "print_format": print_format}
            for doctype, print_format in PRINT_FORMATS.items()
        ],
        "tills": get_tills_without_qr_code(),
        "receipt": get_receipt_format(),
    }


@frappe.whitelist(methods=["POST"])
def use_print_formats(doctypes: list[str] | str, tills: list[str] | str):
    """Make the print formats of this app the default ones of these documents and POS Profiles."""
    frappe.only_for("System Manager")
    doctypes, tills = frappe.parse_json(doctypes), frappe.parse_json(tills)
    for doctype in doctypes:
        if doctype not in PRINT_FORMATS:
            frappe.throw(_("This app has no print format for {0}.").format(_(doctype)))
        frappe.make_property_setter(
            {
                "doctype_or_field": "DocType",
                "doctype": doctype,
                "property": "default_print_format",
                "value": PRINT_FORMATS[doctype],
            }
        )
        frappe.clear_cache(doctype=doctype)
    for till in tills:
        profile = frappe.get_doc("POS Profile", till)
        profile.print_format = get_receipt_format()
        profile.save()


def withdraw_print_formats():
    """Before the app is removed. A POS Profile with a print format that is gone cannot be saved."""
    names = frappe.get_all("Print Format", filters={"module": MODULE}, pluck="name") or [""]
    for till in frappe.get_all("POS Profile", filters={"print_format": ["in", names]}, pluck="name"):
        frappe.db.set_value("POS Profile", till, "print_format", None)
    for setter in frappe.get_all(
        "Property Setter",
        filters={"property": "default_print_format", "value": ["in", names]},
        fields=["name", "doc_type"],
    ):
        frappe.delete_doc("Property Setter", setter.name, force=True, ignore_permissions=True)
        frappe.clear_cache(doctype=setter.doc_type)
