"""One FBR Sales Tax Report with a filter replaces the seven reports of the provinces."""

import json

import frappe

NEW = "FBR Sales Tax Report"
OLD = {
    f"{NEW} - Punjab": "PUNJAB",
    f"{NEW} - Sindh": "SINDH",
    f"{NEW} - KPK": "KHYBER PAKHTUNKHWA",
    f"{NEW} - Balochistan": "BALOCHISTAN",
    f"{NEW} - Capital Territory": "CAPITAL TERRITORY",
    f"{NEW} - Gilgit Baltistan": "GILGIT BALTISTAN",
    f"{NEW} - Azad Jammu and Kashmir": "AZAD JAMMU AND KASHMIR",
}


def execute():
    for name, province in OLD.items():
        for doctype, link, filters in (
            ("Auto Email Report", "report", "filters"),
            ("Dashboard Chart", "report_name", "filters_json"),
            ("Number Card", "report_name", "filters_json"),
        ):
            for row in frappe.get_all(doctype, filters={link: name}, fields=["name", filters]):
                values = {link: NEW, filters: _add_province(row[filters], province)}
                frappe.db.set_value(doctype, row.name, values, update_modified=False)
        # Copies with other columns, saved by users.
        for row in frappe.get_all("Report", filters={"reference_report": name}, fields=["name", "json"]):
            settings = _parse(row.json)
            settings["filters"] = {**(settings.get("filters") or {}), "province": province}
            frappe.db.set_value(
                "Report",
                row.name,
                {"reference_report": NEW, "json": json.dumps(settings)},
                update_modified=False,
            )
        for doctype in ("Workspace Link", "Workspace Shortcut"):
            frappe.db.set_value(
                doctype, {"link_to": name}, {"link_to": NEW, "label": NEW}, update_modified=False
            )
        # Who may open it, if that was changed on this site.
        if not frappe.db.exists("Custom Role", {"report": NEW}):
            frappe.db.set_value("Custom Role", {"report": name}, "report", NEW, update_modified=False)
    # Migrate itself deletes standard reports without files.


def _parse(text):
    try:
        value = json.loads(text or "{}")
    except ValueError:
        value = {}
    return value if isinstance(value, dict) else {}


def _add_province(filters, province):
    return json.dumps({**_parse(filters), "province": province})
