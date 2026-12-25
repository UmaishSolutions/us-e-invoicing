import re
from pathlib import Path
from unittest.mock import patch

import frappe

from fbr_e_invoicing import __version__
from fbr_e_invoicing.api.fbr_test_case import FBRTestCase
from fbr_e_invoicing.api.permissions import check_app_permission, is_on_apps_screen
from fbr_e_invoicing.fbr_e_invoicing.report.fbr_invoice_status import fbr_invoice_status
from fbr_e_invoicing.patches.v1_15 import become_an_app_of_its_own

APP = Path(frappe.get_app_path("fbr_e_invoicing"))
DESK_FOLDERS = ("public/js", "public/css", "fbr_e_invoicing")
SIDEBARS = [frappe.get_file_json(str(path)) for path in APP.glob("fbr_e_invoicing/sidebar/*/*.json")]
NAMES = {sidebar["name"] for sidebar in SIDEBARS}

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

    def test_scripts_load_the_functions_they_call(self):
        """Nothing else loads them: `fbr_e_invoicing` does not exist on a form or report without these."""
        library = "public/js/fbr_ui.js"
        checked = 0
        for path in [path for folder in DESK_FOLDERS for path in (APP / folder).rglob("*.js")]:
            name, text = str(path.relative_to(APP)), path.read_text()
            # Not the addresses of Python methods, which are texts
            called = re.search(r"""(?<!["'`/\w.])fbr_e_invoicing\.\w""", text)
            # What another of these scripts includes comes with that script.
            is_included = path.parent.name == "js" and path.name.startswith("fbr_")
            if not called or name == library or is_included:
                continue
            self.assertIn('{% include "fbr_e_invoicing/public/js/fbr_', text, name)
            checked += 1
        self.assertGreater(checked, 25)

    def test_scripts_do_not_replace_the_functions_of_others(self):
        """They share `fbr_e_invoicing`, and the desk loads the script of a form only once. If two of them
        name a function in the same way, a form calls that of the one that was opened last."""
        owners = {}
        for path in [path for folder in DESK_FOLDERS for path in (APP / folder).rglob("*.js")]:
            text = path.read_text()
            names = re.findall(r"^fbr_e_invoicing\.(\w+) = ", text, re.MULTILINE)
            for block in re.findall(
                r"^Object\.assign\(fbr_e_invoicing, \{\n(.*?)^\}\);", text, re.MULTILINE | re.DOTALL
            ):
                names += re.findall(r"^\t(?:async )?(\w+)(?=\(|:|,$)", block, re.MULTILINE)
            for name in names:
                self.assertNotIn(name, owners, f"{path.name} and {owners.get(name)}")
                owners[name] = path.name
        self.assertGreater(len(owners), 80)

    def test_home_page_block_uses_names_for_colors(self):
        block = frappe.get_file_json(str(APP / "fixtures/custom_html_block.json"))[0]
        for pattern, better in OUTDATED.items():
            for part in ("html", "style", "script"):
                self.assertIsNone(re.search(pattern, block[part]), f"{part}: use {better}")

    def test_files_of_every_page_exist(self):
        hooks = frappe.get_hooks(app_name="fbr_e_invoicing")
        logo = hooks["add_to_apps_screen"][0]["logo"]
        addresses = [*hooks["app_include_css"], *hooks["app_include_icons"], logo]
        self.assertEqual(len(addresses), 3)
        for address in addresses:
            path = address.partition("?")[0].removeprefix("/assets/fbr_e_invoicing/")
            self.assertTrue((APP / "public" / path).is_file(), address)
        # Browsers keep the file for long: after an update they have to ask for another address.
        for address in [*hooks["app_include_css"], *hooks["app_include_icons"]]:
            self.assertTrue(address.endswith(f"?v={__version__}"), address)

    def test_help_links_lead_to_a_heading_of_the_guides(self):
        """`documentation` of a DocType: Frappe shows it as Help on the form and in the list."""
        folder = APP.parent / "docs"
        if not folder.is_dir():
            self.skipTest("Installed without its guides")
        anchors = {}
        for guide in folder.glob("*.md"):
            headings = re.findall(r"^#+ (.+)$", guide.read_text(), re.MULTILINE)
            # As GitHub names them.
            slugs = {
                re.sub(r"[^\w\- ]", "", heading).strip().lower().replace(" ", "-") for heading in headings
            }
            anchors[guide.name] = {"", *slugs}
        for path in APP.glob("fbr_e_invoicing/doctype/*/*.json"):
            doctype = frappe.get_file_json(str(path))
            link = doctype.get("documentation") or ""
            if doctype.get("istable") or doctype["name"] == "Province":
                continue
            guide, _hash, anchor = link.partition("/blob/develop/docs/")[2].partition("#")
            self.assertIn(anchor, anchors.get(guide, ()), doctype["name"])

    def test_icons_of_the_app_are_drawn(self):
        symbols = set(re.findall(r'id="icon-([\w-]+)"', (APP / "public/icons/module-icons.svg").read_text()))
        dock = frappe.get_file_json(str(APP / "dock/fbr_e_invoicing/fbr_e_invoicing.json"))
        icons = {row["icon"] for row in dock["items"]} | {sidebar["header_icon"] for sidebar in SIDEBARS}
        self.assertEqual(icons, symbols)

    def test_app_is_an_app_of_its_own(self):
        hooks = frappe.get_hooks(app_name="fbr_e_invoicing")
        entry = hooks["add_to_apps_screen"][0]
        self.assertEqual((entry["title"], entry["route"]), ("Pak Compliance", hooks["app_home"][0]))
        # With the logos of three apps, the login page shows Frappe's instead of ERPNext's.
        self.assertFalse(hooks.get("app_logo_url"))
        if not frappe.db.exists("DocType", "Dock"):
            self.skipTest("The first releases of version 16 have no rail.")
        dock = frappe.get_doc("Dock", {"app": "fbr_e_invoicing", "standard": 1})
        self.assertFalse(dock.mount_on, "The entries would be on the rail of that app.")
        self.assertEqual(
            {(row.link_type, row.link_to) for row in dock.items}, {("Sidebar", n) for n in NAMES}
        )
        self.assertEqual(set(frappe.get_all("Sidebar", {"app": "fbr_e_invoicing"}, pluck="name")), NAMES)

    def test_who_sees_the_app(self):
        user = frappe.get_doc(doctype="User", email="sees-app@example.com", first_name="Sees")
        user.append("roles", {"role": "Accounts User"})
        user.insert()

        def on_apps_screen(module, blocked):
            user.set("block_modules", [{"module": module}] if blocked else [])
            user.save()
            with self.set_user(user.name):
                return is_on_apps_screen(), check_app_permission()

        self.assertEqual(on_apps_screen("Stock", True), (True, True))
        self.assertEqual(on_apps_screen("FBR E-Invoicing", True), (False, True))
        self.assertEqual(on_apps_screen("FBR E-Invoicing", False), (True, True))
        user.set("roles", [{"role": "Sales User"}])
        self.assertEqual(on_apps_screen("Stock", True), (False, False))

    def test_every_screen_of_the_app_is_in_a_sidebar(self):
        module = {"module": "FBR E-Invoicing"}
        screens = {
            *frappe.get_all("DocType", {**module, "istable": 0}, pluck="name"),
            *frappe.get_all("Report", module, pluck="name"),
            *frappe.get_all("Page", module, pluck="name"),
            *frappe.get_all("Workspace", module, pluck="name"),
        }
        links = [row["link_to"] for sidebar in SIDEBARS for row in sidebar["items"] if row["link_to"]]
        self.assertEqual(screens - set(links), set())

    def test_documents_of_erpnext_stay_in_erpnext(self):
        """Frappe opens a document in the module it belongs to, but only if the sidebar of that
        module lists it. Otherwise it would open in this app, wherever the user comes from."""
        if not frappe.db.exists("DocType", "Sidebar"):
            self.skipTest("The first releases of version 16 have one sidebar for each app.")
        checked = 0
        for sidebar in SIDEBARS:
            for row in sidebar["items"]:
                if row["link_type"] != "DocType" or not row["link_to"]:
                    continue
                module = frappe.db.get_value("DocType", row["link_to"], "module")
                if module == "FBR E-Invoicing":
                    continue
                own = frappe.get_all("Sidebar", {"module": module}, pluck="name")
                listed = {"parenttype": "Sidebar", "parent": ["in", own], "link_to": row["link_to"]}
                self.assertTrue(
                    frappe.db.exists("Sidebar Item", listed), f"{sidebar['name']}: {row['link_to']}"
                )
                checked += 1
        self.assertGreater(checked, 5)

    def test_upgrade_keeps_what_people_rearranged(self):
        if not frappe.db.exists("DocType", "Custom Sidebar"):
            self.skipTest("The first releases of version 16 have no such record.")
        old = {"doctype": "Sidebar", "name": "Pak Compliance", "title": "Pak Compliance"}
        frappe.get_doc(
            {**old, "module": "FBR E-Invoicing", "app": "fbr_e_invoicing", "standard": 1}
        ).db_insert()
        layer = frappe.new_doc("Custom Sidebar", module="FBR E-Invoicing", sidebar="Pak Compliance")
        layer.name = "rearranged"
        layer.db_insert()
        become_an_app_of_its_own.execute()
        self.assertFalse(frappe.db.exists("Sidebar", "Pak Compliance"))
        self.assertEqual(frappe.db.get_value("Custom Sidebar", "rearranged", "sidebar"), "FBR E-Invoicing")
        become_an_app_of_its_own.execute()

    def test_upgrade_renews_the_logo(self):
        icon = {"doctype": "Desktop Icon", "name": "old", "label": "old", "app": "fbr_e_invoicing"}
        frappe.get_doc({**icon, "logo_url": "/assets/fbr_e_invoicing/icon.png"}).db_insert()
        become_an_app_of_its_own.execute()
        logo = frappe.get_hooks("add_to_apps_screen", app_name="fbr_e_invoicing")[0]["logo"]
        self.assertEqual(frappe.db.get_value("Desktop Icon", "old", "logo_url"), logo)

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
