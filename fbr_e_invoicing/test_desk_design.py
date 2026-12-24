import re
from pathlib import Path
from unittest.mock import patch

import frappe

from fbr_e_invoicing import __version__
from fbr_e_invoicing.api.fbr_test_case import FBRTestCase
from fbr_e_invoicing.fbr_e_invoicing.report.fbr_invoice_status import fbr_invoice_status

APP = Path(frappe.get_app_path("fbr_e_invoicing"))
DESK_FOLDERS = ("public/js", "public/css", "fbr_e_invoicing")

# What Frappe's newer desk has replaced, and by what.
OUTDATED = {
    r"\bstyle=": "a class in a CSS file",
    r"indicator-pill": "fbr_e_invoicing.badge",
    r"#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?\b": "a color by its job, such as var(--ink-gray-8)",
    r"\brgba?\(": "a color by its job, such as var(--ink-gray-8)",
    r"--(?:gray|blue|red|green|orange|yellow)-\d": "a color by its job, such as var(--ink-gray-8)",
    r"var\(--(?:text-muted|text-color|text-light|border-color|bg-color|fg-color|control-bg|card-bg)\)": (
        "a color by its job, such as var(--ink-gray-8)"
    ),
    r"\b(?:d-flex|align-items-\w+|justify-content-\w+|flex-shrink-0|text-nowrap|table-sm)\b": (
        "a class of fbr_desk.css: these are gone in version 17"
    ),
    r"!important": "a more exact selector",
}
# Where the parts are chosen, with what the first releases of version 16 need instead.
EXCEPTIONS = {
    "public/js/fbr_ui.js": {r"indicator-pill"},
    "public/css/fbr_desk.css": {
        r"var\(--(?:text-muted|text-color|text-light|border-color|bg-color|fg-color|control-bg|card-bg)\)"
    },
}


class TestDeskDesign(FBRTestCase):
    def test_screens_use_the_parts_of_frappe(self):
        files = [
            path
            for folder in DESK_FOLDERS
            for path in (APP / folder).rglob("*")
            if path.suffix in (".js", ".css")
        ]
        self.assertGreater(len(files), 15)
        for path in files:
            name = str(path.relative_to(APP))
            for number, line in enumerate(path.read_text().splitlines(), 1):
                for pattern, better in OUTDATED.items():
                    if pattern in EXCEPTIONS.get(name, ()):
                        continue
                    self.assertIsNone(re.search(pattern, line), f"{name}:{number}: use {better}")

    def test_home_page_block_uses_names_for_colors(self):
        block = frappe.get_file_json(str(APP / "fixtures/custom_html_block.json"))[0]
        for pattern, better in OUTDATED.items():
            for part in ("html", "style", "script"):
                self.assertIsNone(re.search(pattern, block[part]), f"{part}: use {better}")

    def test_files_of_every_page_exist(self):
        hooks = frappe.get_hooks(app_name="fbr_e_invoicing")
        addresses = [*hooks["app_include_css"], *hooks["app_include_icons"]]
        self.assertEqual(len(addresses), 2)
        for address in addresses:
            path = address.partition("?")[0].removeprefix("/assets/fbr_e_invoicing/")
            self.assertTrue((APP / "public" / path).is_file(), address)
        # Browsers keep the file for long: after an update they have to ask for another address.
        self.assertTrue(hooks["app_include_css"][0].endswith(f"?v={__version__}"))

    def test_icons_of_the_app_are_drawn(self):
        symbols = set(re.findall(r'id="icon-([\w-]+)"', (APP / "public/icons/module-icons.svg").read_text()))
        dock = frappe.get_file_json(str(APP / "dock/fbr_e_invoicing/fbr_e_invoicing.json"))
        sidebar = frappe.get_file_json(
            str(APP / "fbr_e_invoicing/sidebar/pak_compliance/pak_compliance.json")
        )
        self.assertEqual({*(row["icon"] for row in dock["items"]), sidebar["header_icon"]}, symbols)

    def test_app_is_on_the_rail_of_erpnext(self):
        if not frappe.db.exists("DocType", "Dock"):
            self.skipTest("The first releases of version 16 have no rail.")
        dock = frappe.get_doc("Dock", {"app": "fbr_e_invoicing"})
        self.assertEqual(dock.mount_on, "erpnext")
        self.assertEqual(
            [(row.link_type, row.link_to) for row in dock.items], [("Sidebar", "Pak Compliance")]
        )
        self.assertTrue(frappe.db.exists("Sidebar", "Pak Compliance"))

    def test_nothing_to_correct_is_no_warning(self):
        def get_color(limit, left):
            allowance = frappe._dict(limit=limit, left=left, currency="PKR")
            with (
                patch.object(fbr_invoice_status, "may_see_allowance", return_value=True),
                patch.object(fbr_invoice_status, "get_correction_allowance", return_value=allowance),
            ):
                return fbr_invoice_status.get_summary([], frappe._dict(company=self.company.name))[-1][
                    "indicator"
                ]

        self.assertEqual(get_color(0, 0), "")
        self.assertEqual(get_color(500, 200), "")
        self.assertEqual(get_color(500, 0), "Red")
