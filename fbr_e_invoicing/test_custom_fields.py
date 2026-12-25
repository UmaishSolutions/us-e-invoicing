import json
from pathlib import Path
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from fbr_e_invoicing.patches.v1_16 import make_room_in_tables as make_room

VARCHAR = {"Autocomplete", "Color", "Data", "Dynamic Link", "Link", "Phone", "Read Only", "Select"}
# Bytes that the fields of version 1.15 reserved in a row. MariaDB allows 65,535 for all fields of a
# table together, and there are sites where other apps have used up the rest.
ROOM = {
    "Account": 562,
    "Company": 8430,
    "Customer": 3934,
    "Item": 3934,
    "Item Group": 1124,
    "POS Invoice": 3934,
    "POS Invoice Item": 1124,
    "Purchase Invoice": 1686,
    # Less than half of this table is in use in versions 16 and 17.
    "Purchase Invoice Item": 258,
    "Sales Invoice": 5058,
    "Sales Invoice Item": 1686,
    "Supplier": 2248,
    "Tax Withholding Category": 562,
    "UOM": 562,
}


def get_custom_fields():
    folder = Path(frappe.get_app_path("fbr_e_invoicing", "fbr_e_invoicing", "custom"))
    return {
        data["doctype"]: {field["fieldname"]: field for field in data["custom_fields"]}
        for data in (json.loads(path.read_text()) for path in folder.glob("*.json"))
    }


class TestCustomFields(IntegrationTestCase):
    def test_new_fields_fit_into_full_tables(self):
        for doctype, fields in get_custom_fields().items():
            used = sum(
                # Frappe reserves at least 64 characters, of 4 bytes each.
                max(field.get("length") or 140, 64) * 4 + 2
                for field in fields.values()
                if field["fieldtype"] in VARCHAR
            )
            self.assertLessEqual(
                used,
                ROOM.get(doctype, 0),
                f"{doctype}: `migrate` would stop with 'Row size too large' on sites with many apps. Give "
                "new fields a length of 64, and make older ones shorter in a patch before the model sync.",
            )

    def test_short_fields(self):
        fields = get_custom_fields()
        for doctype, fieldnames in make_room.FIELDS.items():
            for fieldname in fieldnames:
                field = fields[doctype][fieldname]
                self.assertEqual(field["length"], make_room.LENGTH, fieldname)
                self.assertEqual(frappe.db.get_column_type(doctype, fieldname), "varchar(64)", fieldname)
                if field["fieldtype"] == "Select":
                    longest = max(len(option) for option in field["options"].split("\n"))
                    self.assertLessEqual(longest, make_room.LENGTH, fieldname)

    def test_patch_cuts_nothing_off(self):
        fieldname = "custom_fbr_mode"
        frappe.db.set_value("Company", {}, fieldname, "Sandbox Testing")
        for length, is_shortened in ((64, True), (14, False)):
            with (
                patch.object(make_room, "LENGTH", length),
                patch.object(frappe.db, "get_column_type", return_value="varchar(140)"),
                patch.object(frappe.db, "change_column_type") as change,
            ):
                make_room.shorten("Company", fieldname)
            self.assertEqual(change.called, is_shortened)
