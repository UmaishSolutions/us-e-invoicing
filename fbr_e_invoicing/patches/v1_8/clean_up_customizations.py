"""Take back what this app changed in doctypes of ERPNext, and drop fields it no longer has.

It used to ship the form layout and the list columns of the site it was developed on. Only
values that are still the shipped ones are removed, so whatever was changed on this site stays.
"""

import json
from pathlib import Path

import frappe
from erpnext.utilities.naming import set_by_naming_series
from frappe.modules.utils import sync_customizations
from frappe.utils import cstr

MODULE = "FBR E-Invoicing"

# {doctype: {property: {value: fields}}}
SHIPPED_SETTERS = {
    "Customer": {
        "in_list_view": {
            "0": ("customer_group", "stn", "territory"),
            "1": ("customer_name", "customer_type", "nic", "ntn"),
        },
        "hidden": {"0": ("naming_series",)},
        "options": {"CUST-.YYYY.-": ("naming_series",)},
        "reqd": {"1": ("naming_series",)},
    },
    "Item": {
        "default": {"": ("naming_series",)},
        "hidden": {"0": ("barcodes", "item_code"), "1": ("naming_series",)},
        "in_list_view": {
            "0": (
                "allow_negative_stock",
                "disabled",
                "enable_deferred_revenue",
                "has_variants",
                "include_item_in_manufacturing",
                "is_purchase_item",
                "is_sales_item",
                "naming_series",
                "no_of_months",
                "opening_stock",
                "stock_uom",
                "valuation_rate",
            ),
            "1": ("has_serial_no", "is_fixed_asset", "is_stock_item", "item_group", "item_name"),
        },
        "in_standard_filter": {"0": ("has_variants",)},
        "reqd": {"0": ("naming_series",), "1": ("item_code",)},
        # `is_stock_item` keeps the default 0 on this site: people have got used to it, and an
        # item that was made a stock item by mistake cannot be changed back once it is used.
    },
    # The province of the buyer has a field of its own now.
    "POS Invoice": {
        "fetch_from": {"customer.custom_province": ("tax_category",)},
        "fetch_if_empty": {"1": ("tax_category",)},
    },
    "Sales Invoice": {
        "fetch_from": {"customer.custom_province": ("tax_category",)},
        "fetch_if_empty": {"1": ("tax_category",)},
    },
    # With a rate in the row, ERPNext charges the tax on items that have another one as well.
    "Sales Taxes and Charges": {
        "fetch_from": {"account_head.tax_rate": ("rate",)},
        "fetch_if_empty": {"1": ("rate",)},
    },
}
# Fields that exist on no site. Customize Form would have left them out of its own order.
FOREIGN_FIELDS_IN_ORDER = ("sale_type", "customer_code")

CLIENT_SCRIPTS = (
    "FBR E Invoicing Company Client Script",
    "FBR E Invoicing POS Invoice Client Script",
    "FBR E Invoicing Sales Invoice Client Script",
)
NUMBER_CARDS = ("FBR Invalid Invoices Last Week", "FBR Valid Invoices Last Week")


def execute():
    adopt_custom_fields()
    remove_shipped_setters()
    remove_old_fields()
    for doctype, names in (("Client Script", CLIENT_SCRIPTS), ("Number Card", NUMBER_CARDS)):
        for name in names:
            frappe.delete_doc_if_exists(doctype, name, force=True)
    # The other patches of this version need the new fields.
    sync_customizations("fbr_e_invoicing")
    frappe.clear_cache()


def adopt_custom_fields():
    """Fields that patches created count as system generated, and version 17 never updates those."""
    for path in Path(frappe.get_module_path(MODULE, "custom")).glob("*.json"):
        customization = json.loads(path.read_text())
        frappe.db.set_value(
            "Custom Field",
            {
                "dt": customization["doctype"],
                "fieldname": ["in", [field["fieldname"] for field in customization["custom_fields"]]],
            },
            {"is_system_generated": 0, "module": MODULE},
            update_modified=False,
        )


def remove_shipped_setters():
    items_by_series = frappe.db.get_single_value("Stock Settings", "item_naming_by") == "Naming Series"
    for doctype, properties in SHIPPED_SETTERS.items():
        for property_name, values in properties.items():
            for value, fieldnames in values.items():
                _delete_setters(doctype, property_name, value, fieldnames)
    if not items_by_series:
        # Otherwise items are being numbered with it.
        _delete_setters("Item", "options", "YYYY.-", ("naming_series",))
    for setter in frappe.get_all(
        "Property Setter", {"doc_type": "Item", "property": "field_order"}, ["name", "value"]
    ):
        if all(f'"{fieldname}"' in cstr(setter.value) for fieldname in FOREIGN_FIELDS_IN_ORDER):
            frappe.delete_doc("Property Setter", setter.name, force=True)

    # The way ERPNext itself sets them.
    set_by_naming_series("Item", "item_code", items_by_series, hide_name_field=True, make_mandatory=0)
    set_by_naming_series(
        "Customer",
        "customer_name",
        frappe.db.get_single_value("Selling Settings", "cust_master_name") == "Naming Series",
        hide_name_field=False,
    )


def _delete_setters(doctype, property_name, value, fieldnames):
    for setter in frappe.get_all(
        "Property Setter",
        {"doc_type": doctype, "property": property_name, "field_name": ["in", fieldnames]},
        ["name", "value"],
    ):
        if cstr(setter.value) == value:
            frappe.delete_doc("Property Setter", setter.name, force=True)


def remove_old_fields():
    """Fields of other apps that slipped in, and two that are no longer used.

    Deleting a field leaves its column in the database.
    """
    fields = [
        ("Company", "custom_fbr_stats_section"),
        ("Customer", "contact_person"),
        ("Customer", "custom_customer_category"),
    ]
    if "lending" not in frappe.get_installed_apps():
        fields.extend([("Customer", "is_npa"), ("Customer", "loan_details_tab")])
    for doctype, fieldname in fields:
        if not _has_data(doctype, fieldname):
            frappe.delete_doc_if_exists("Custom Field", f"{doctype}-{fieldname}", force=True)


def _has_data(doctype, fieldname):
    if not frappe.db.has_column(doctype, fieldname):
        return False
    # "Bill To" was the first choice of the customer category, so forms filled it in.
    nothing_entered = ["", "0", "Bill To"]
    return bool(frappe.db.get_value(doctype, {fieldname: ["not in", nothing_entered]}, "name"))
