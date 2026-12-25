import json
import re
from pathlib import Path
from unittest.mock import Mock, patch

import frappe
import requests
from frappe.desk.doctype.dashboard_chart.dashboard_chart import has_permission as may_see_chart
from frappe.desk.notifications import get_open_count
from frappe.utils import add_days, add_to_date, getdate, now_datetime, nowdate, random_string

from fbr_e_invoicing.api import fbr_alerts, fbr_client, fbr_dashboard, fbr_queue
from fbr_e_invoicing.api.fbr_client import UNCONFIRMED
from fbr_e_invoicing.api.fbr_closing import make_closing
from fbr_e_invoicing.api.fbr_setup import (
    get_reporting_start,
    get_setup_guide,
    get_setup_steps,
    note_restored_database,
)
from fbr_e_invoicing.api.fbr_test_case import FBRTestCase, LiveTestCase, fbr_answer
from fbr_e_invoicing.api.permissions import check_app_permission
from fbr_e_invoicing.fbr_e_invoicing.dashboard_chart_source.fbr_invoice_status import (
    fbr_invoice_status as chart,
)
from fbr_e_invoicing.patches.v1_17.remember_live_site import execute as remember_live_site
from fbr_e_invoicing.utils import SETTINGS, get_configuration_error, is_copy, is_live

OFFLINE = requests.exceptions.ConnectTimeout("no route to FBR")
BROKEN = fbr_answer(http_status=500, body={"message": "Oops"})


class TestDashboard(LiveTestCase):
    def setUp(self):
        super().setUp()
        self.set_company(custom_fbr_reporting_since=add_days(nowdate(), -10))
        frappe.defaults.set_user_default("Company", self.company.name)

    def one_of_each(self):
        """An invoice in every state, and some that are none of FBR's business."""
        docs = {}
        for state, answer in (
            ("accepted", fbr_answer()),
            ("rejected", fbr_answer("Invalid")),
            ("failed", BROKEN),
            ("unconfirmed", requests.ReadTimeout("slow")),
            ("waiting", OFFLINE),
        ):
            docs[state] = self.invoice(submit=True)
            with patch("fbr_e_invoicing.api.fbr_queue.get_max_attempts", return_value=1):
                self.process(docs[state], answer)
        docs["not_reported"] = self.invoice(submit=True)
        docs["draft"] = self.invoice()
        docs["unticked"] = self.invoice(submit=True, custom_submit_to_fbr=0)
        docs["before"] = self.invoice(submit=True)
        docs["before"].db_set("posting_date", add_days(nowdate(), -11))
        return docs

    def test_invoices_that_fbr_does_not_have(self):
        docs = self.one_of_each()
        data = fbr_dashboard.get_dashboard()
        self.assertEqual(
            (data["company"], data["production"], data["enabled"]), (self.company.name, True, True)
        )
        self.assertEqual(data["counts"], dict.fromkeys(fbr_dashboard.STATES, 1))
        # The most urgent first.
        self.assertEqual(
            [(row.state, row.name) for row in data["invoices"]],
            [(state, docs[state].name) for state in fbr_dashboard.STATES],
        )
        messages = {row.state: row.message for row in data["invoices"]}
        self.assertIn("IRIS", messages["unconfirmed"])
        self.assertEqual(messages["rejected"], "Bad HS Code")
        self.assertIn("Oops", messages["failed"])
        self.assertIn("did not answer in time", messages["waiting"])
        row = data["invoices"][0]
        self.assertEqual((row.customer_name, row.base_grand_total), (self.customer, 236))

        self.assertEqual((data["month"].invoices, data["month"].value, data["month"].tax), (1, 200, 36))
        trend = data["trend"]
        self.assertEqual((trend["dates"][-1], trend["accepted"][-1], trend["missing"][-1]), (nowdate(), 1, 5))
        self.assertEqual(len(trend["dates"]), fbr_dashboard.TREND_DAYS)
        # Everything has to survive the way to the browser.
        json.loads(frappe.as_json(data))

    def test_invoices_that_wait_for_more_than_a_day(self):
        def get_notice():
            texts = [row["text"] for row in fbr_dashboard.get_dashboard()["notices"]]
            return next((text for text in texts if "24 hours" in text), None)

        docs = [self.invoice(submit=True) for _count in range(2)]
        self.assertIsNone(get_notice())
        docs[0].db_set("posting_date", add_days(nowdate(), -2))
        self.assertTrue(get_notice().startswith("1 invoice is older"))
        docs[1].db_set("posting_date", add_days(nowdate(), -3))
        self.assertTrue(get_notice().startswith("2 invoices are older"))
        # FBR's test system has no such rule.
        self.set_company(custom_fbr_mode="Sandbox Testing")
        self.assertIsNone(get_notice())

    def test_connections(self):
        for doctype, items, fieldname in (
            ("Sales Invoice", {"FBR Logs", "FBR Queue"}, "document_name"),
            ("POS Invoice", {"FBR Logs", "FBR Queue"}, "document_name"),
            ("Customer", {"FBR Withholding Certificate", "FBR Tax Deposit"}, "party"),
            ("Supplier", {"FBR Withholding Certificate", "FBR Tax Deposit"}, "party"),
        ):
            data = frappe.get_meta(doctype).get_dashboard_data()
            listed = {item for group in data.transactions for item in group["items"]}
            self.assertLessEqual(items, listed, doctype)
            self.assertEqual({data.non_standard_fieldnames[item] for item in items}, {fieldname})
        doc = self.invoice(submit=True)
        self.process(doc, fbr_answer())
        counts = get_open_count(doc.doctype, doc.name, ["FBR Logs", "FBR Queue"])["count"]
        found = {row["doctype"]: row["count"] for row in counts["external_links_found"]}
        self.assertEqual(found["FBR Logs"], 1)

    def test_cards_and_chart_agree_with_the_dashboard(self):
        self.one_of_each()
        self.assertEqual(fbr_dashboard.get_attention_card()["value"], 4)
        self.assertEqual(fbr_dashboard.get_waiting_card()["value"], 1)
        self.assertEqual(fbr_dashboard.get_accepted_card()["value"], 1)
        data = chart.get()
        self.assertEqual([sum(row["values"]) for row in data["datasets"]], [1, 5])
        for name in ("FBR Needs Attention", "FBR Waiting", "FBR Accepted This Month"):
            self.assertTrue(frappe.get_attr(frappe.db.get_value("Number Card", name, "method")))

    def test_more_invoices_than_one_page(self):
        for _count in range(25):
            self.invoice(submit=True)
        self.assertEqual(fbr_dashboard.get_open_counts(self.company.name)["not_reported"], 25)
        self.assertEqual(len(fbr_dashboard.get_attention_list(self.company.name, limit=10)), 10)

    def test_each_state_gets_its_share_of_the_list(self):
        for _count in range(4):
            self.invoice(submit=True)
        rejected = self.invoice(submit=True)
        self.process(rejected, fbr_answer("Invalid"))
        rows = fbr_dashboard.get_attention_list(self.company.name, limit=2)
        self.assertEqual(len(rows), 3)
        self.assertIn(rejected.name, [row["name"] for row in rows])

    def test_returns_count_if_the_company_reports_them(self):
        from erpnext.controllers.sales_and_purchase_return import make_return_doc

        doc = self.invoice(submit=True)
        self.process(doc, fbr_answer())
        note = make_return_doc(doc.doctype, doc.name)
        note.custom_fbr_note_reason = "Return of goods"
        note.insert().submit()
        self.assertEqual(fbr_dashboard.get_open_invoices(self.company.name), [])
        self.set_company(custom_fbr_return_posting="Post as Debit Note")
        self.assertEqual(
            [row.name for row in fbr_dashboard.get_open_invoices(self.company.name)], [note.name]
        )

    def test_notices(self):
        def notices():
            return " ".join(row["text"] for row in fbr_dashboard.get_notices(self.company.name))

        scheduler = self.enterContext(
            patch.object(fbr_dashboard, "is_scheduler_inactive", return_value=False)
        )
        frappe.db.set_single_value(SETTINGS, "master_data_status", "Up to Date")
        self.assertEqual(notices(), "")
        scheduler.return_value = True
        [notice] = fbr_dashboard.get_notices(self.company.name)
        self.assertIn("scheduler", notice["text"])
        self.assertEqual(notice["route"], ["Form", "System Settings"])
        with self.set_user(self.user("Accounts Manager")):
            [notice] = fbr_dashboard.get_notices(self.company.name)
        self.assertEqual(notice["route"], [])
        scheduler.return_value = False
        self.set_company(custom_fbr_certificate_valid_until=add_days(nowdate(), 5))
        self.assertIn("certificate expires", notices())
        self.set_company(custom_fbr_certificate_valid_until=add_days(nowdate(), -5))
        self.assertIn("certificate expired", notices())
        frappe.db.set_single_value(
            SETTINGS, {"master_data_status": "Failed", "master_data_message": "HTTP 500"}
        )
        self.assertIn("HTTP 500", notices())
        self.process(self.invoice(submit=True), OFFLINE)
        self.assertIn("Sending is paused", notices())
        self.assertIn("Operational Failure", notices())
        self.set_company(custom_fbr_mode="")
        self.assertIn("choose the Mode", notices())

    def test_nothing_takes_invoices_out_of_the_queue(self):
        def texts():
            return " ".join(row["text"] for row in fbr_dashboard.get_notices(self.company.name))

        doc = self.invoice(submit=True)
        fbr_queue.queue_invoice(doc.doctype, doc.name)
        self.assertNotIn("background workers", texts())
        self.queue_item(doc).db_set("next_retry_at", add_to_date(now_datetime(), hours=-3))
        self.assertIn("background workers", texts())
        # One that is busy with others is no problem.
        self.process(self.invoice(submit=True), fbr_answer())
        self.assertNotIn("background workers", texts())

    def test_nights_without_a_closing(self):
        def texts():
            return " ".join(row["text"] for row in fbr_dashboard.get_notices(self.company.name))

        self.assertNotIn("not closed", texts())
        make_closing(self.company.name, "Day", add_days(nowdate(), -2))
        # Yesterday is closed tonight, or tomorrow if that fails.
        self.assertNotIn("not closed", texts())
        frappe.db.set_value(
            "FBR Closing", {"company": self.company.name}, "from_date", add_days(nowdate(), -3)
        )
        self.assertIn("not closed", texts())
        with self.set_user(self.user("Sales User")):
            self.assertNotIn("not closed", texts())

    def test_nobody_sees_more_than_in_the_lists(self):
        self.one_of_each()
        user = self.user("Accounts User")
        with self.set_user(user):
            data = fbr_dashboard.get_dashboard(self.company.name)
            self.assertEqual((len(data["invoices"]), data["steps"]), (5, []))
        # A user of another customer.
        frappe.get_doc(
            doctype="User Permission",
            user=user,
            allow="Customer",
            for_value=self._party("Customer", f"_FBR {random_string(5)}"),
        ).insert()
        with self.set_user(user):
            data = fbr_dashboard.get_dashboard(self.company.name)
            self.assertEqual((data["invoices"], data["month"].invoices), ([], 0))

    def test_only_accounts_see_the_sales_of_a_month(self):
        self.process(self.invoice(submit=True), fbr_answer())
        with self.set_user(self.user("Accounts User")):
            self.assertIsNotNone(fbr_dashboard.get_dashboard(self.company.name)["allowance"])
        with self.set_user(self.user("System Manager")):
            self.assertIsNone(fbr_dashboard.get_dashboard(self.company.name)["allowance"])
        with self.set_user(self.user("Employee")):
            self.assertRaises(frappe.PermissionError, fbr_dashboard.get_dashboard, self.company.name)

    def test_month_only_counts_what_fbr_was_told(self):
        freight = {
            "charge_type": "Actual",
            "account_head": self.account("Freight and Forwarding Charges"),
            "description": "Freight",
            "tax_amount": 50,
        }
        doc = self.invoice()
        doc.append("taxes", freight)
        doc.submit()
        self.process(doc, fbr_answer())
        self.assertEqual(doc.base_total_taxes_and_charges, 86)
        month = fbr_dashboard.get_month(self.company.name)
        self.assertEqual((month.invoices, month.value, month.tax), (1, 200, 36))
        self.assertEqual(fbr_dashboard.count_accepted(self.company.name), 1)

    def test_nobody_is_told_that_all_is_well_without_access(self):
        self.one_of_each()
        status = fbr_dashboard.get_company_status(self.company.name)
        self.assertTrue(status["enabled"] and status["may_read_invoices"] and status["sees_all_invoices"])
        self.assertEqual(status["counts"], dict.fromkeys(fbr_dashboard.STATES, 1))
        with self.set_user(self.user("System Manager")):
            self.assertFalse(fbr_dashboard.get_company_status(self.company.name)["may_read_invoices"])
            self.assertFalse(fbr_dashboard.get_dashboard(self.company.name)["may_read_invoices"])
            self.assertEqual(fbr_dashboard.get_attention_card(), "N/A")
        # Many sales people may only read one of the two.
        only_pos = patch.object(
            frappe, "has_permission", side_effect=lambda doctype, *args, **kwargs: doctype != "Sales Invoice"
        )
        with only_pos:
            status = fbr_dashboard.get_company_status(self.company.name)
        self.assertEqual(status["counts"], dict.fromkeys(fbr_dashboard.STATES, 0))
        self.assertIn("Sales Invoice is left out", status["notices"][0]["text"])
        self.assertTrue(status["may_read_invoices"])
        self.assertFalse(status["sees_all_invoices"])

    def test_who_finds_the_app_on_the_desk(self):
        status_chart = frappe.get_doc("Dashboard Chart", "FBR Invoice Status")
        for role, allowed in (
            ("Accounts Manager", True),
            ("Accounts User", True),
            ("System Manager", True),
            ("Stock User", False),
        ):
            user = self.user(role)
            with self.set_user(user):
                self.assertEqual(check_app_permission(), allowed, role)
                status = fbr_dashboard.get_company_status(self.company.name)
                self.assertEqual(status["may_open_dashboard"], allowed, role)
                self.assertEqual(may_see_chart(status_chart, "read", user), allowed, role)

    def test_links_on_the_desk_lead_somewhere(self):
        # Early version 16 reads `workspace_sidebar`, every later version the sidebars of the modules.
        app = Path(frappe.get_app_path("fbr_e_invoicing"))
        home = app / "fbr_e_invoicing/workspace/pak_compliance/pak_compliance.json"
        sidebars = [*app.glob("fbr_e_invoicing/sidebar/*/*.json"), *app.glob("workspace_sidebar/*.json")]
        self.assertEqual(len(sidebars), 5)
        for path in (home, *sidebars):
            desk = frappe.get_file_json(str(path))
            links = [
                (row.get("link_type") or row["type"], row["link_to"])
                for table in ("links", "shortcuts", "items")
                for row in desk.get(table, [])
                if row.get("link_to")
            ]
            self.assertGreater(len(links), 4, path)
            for doctype, name in links:
                self.assertTrue(frappe.db.exists(doctype, name), f"{path}: {doctype} {name}")

    def test_shared_scripts_start_with_a_comment(self):
        # The include statement stands in a comment, and the first line of the file joins it there.
        app = Path(frappe.get_app_path("fbr_e_invoicing"))
        shared = set()
        for script in app.rglob("*.js"):
            includes = [line for line in script.read_text().splitlines() if "{% include" in line]
            for line in includes:
                match = re.fullmatch(r'// {% include "fbr_e_invoicing/(.+\.js)" %}', line)
                self.assertTrue(match, f"{script}: {line}")
                shared.add(match[1])
        self.assertIn("public/js/fbr_actions.js", shared)
        for path in shared:
            self.assertTrue((app / path).read_text().startswith("//"), path)

    def test_every_page_loads_without_the_rest_of_the_app(self):
        # Frappe imports these files for the login page, on every request and with every sales
        # document. Whatever they import themselves can break all pages of the site.
        hooks = frappe.get_hooks(app_name="fbr_e_invoicing")
        paths = [*hooks["jinja"]["methods"], *hooks["before_request"]]
        for by_name in (hooks["extend_doctype_class"], hooks["erpnext_taxable_base_resolvers"]):
            for own_paths in by_name.values():
                paths.extend(own_paths)
        self.assertGreater(len(paths), 8)
        for path in paths:
            script = frappe.get_module(path.rsplit(".", 1)[0]).__file__
            imports = re.findall(r"^(?:from|import) fbr_e_invoicing.*", Path(script).read_text(), re.M)
            self.assertEqual(imports, [], script)

    def test_company_without_fbr(self):
        self.set_company(custom_fbr_enabled=0)
        data = fbr_dashboard.get_dashboard(self.company.name)
        self.assertFalse(data["enabled"])
        self.assertEqual(fbr_dashboard.get_attention_card()["value"], 0)
        self.assertEqual(sum(sum(row["values"]) for row in chart.get()["datasets"]), 0)


class TestDailySummary(LiveTestCase):
    def test_only_if_something_is_open(self):
        self.process(self.invoice(submit=True), fbr_answer())
        fbr_alerts.send_daily_summary()
        self.sendmail.assert_not_called()

        doc = self.invoice(submit=True)
        self.process(doc, fbr_answer("Invalid"))
        self.sendmail.reset_mock()
        fbr_alerts.send_daily_summary()
        self.sendmail.assert_called_once()
        call = self.sendmail.call_args.kwargs
        self.assertEqual(call["recipients"], ["staff@example.com"])
        for text in ("1 rejected", doc.name, "Bad HS Code", "/desk/fbr-dashboard", "<th", "Reason"):
            self.assertIn(text, call["message"])
        self.assertNotIn("more.", call["message"])
        # A long list is cut off, and says so.
        self.process(self.invoice(submit=True), fbr_answer("Invalid"))
        self.sendmail.reset_mock()
        with patch.object(fbr_alerts, "MAX_IN_SUMMARY", 1):
            fbr_alerts.send_daily_summary()
        self.assertIn("And 1 more.", self.sendmail.call_args.kwargs["message"])

        # Without addresses on the Company it goes to the accounts managers who may see it.
        self.set_company(custom_fbr_alert_emails="")
        manager, stranger = self.user("Accounts Manager"), self.user("Accounts Manager")
        frappe.get_doc(
            doctype="User Permission",
            user=stranger,
            allow="Company",
            for_value=frappe.db.get_value("Company", {"name": ["!=", self.company.name]}),
        ).insert()
        self.sendmail.reset_mock()
        fbr_alerts.send_daily_summary()
        recipients = self.sendmail.call_args.kwargs["recipients"]
        self.assertIn(frappe.db.get_value("User", manager, "email"), recipients)
        self.assertNotIn(frappe.db.get_value("User", stranger, "email"), recipients)
        self.assertTrue(frappe.db.exists("Notification Log", {"for_user": manager}))

        self.sendmail.reset_mock()
        frappe.db.set_single_value(SETTINGS, "daily_summary", 0)
        fbr_alerts.send_daily_summary()
        frappe.db.set_single_value(SETTINGS, "daily_summary", 1)
        self.set_company(custom_fbr_mode="Sandbox Testing")
        fbr_alerts.send_daily_summary()
        self.sendmail.assert_not_called()


class TestCopies(LiveTestCase):
    """The database of a live site is restored elsewhere, for a test or on a new server."""

    def test_site_is_remembered_when_a_company_goes_live(self):
        frappe.db.set_single_value(SETTINGS, "live_site", "")
        remember_live_site()
        self.assertEqual(frappe.db.get_single_value(SETTINGS, "live_site"), frappe.local.site)
        self.assertFalse(is_copy())
        self.set_company(custom_fbr_mode="Sandbox Testing")
        frappe.db.set_single_value(SETTINGS, "live_site", "")
        remember_live_site()
        self.assertFalse(frappe.db.get_single_value(SETTINGS, "live_site"))
        self.go_live()
        self.assertEqual(frappe.db.get_single_value(SETTINGS, "live_site"), frappe.local.site)

    def test_a_copy_reports_nothing(self):
        doc = self.invoice(submit=True)
        fbr_queue.queue_invoice(doc.doctype, doc.name)
        frappe.db.set_single_value(SETTINGS, "live_site", "erp.example.com")
        self.assertTrue(is_copy())
        self.assertFalse(is_live(self.company.name))
        self.assertIn("copy of the site erp.example.com", get_configuration_error(self.company.name))
        with self.fbr_says(fbr_answer()) as post:
            fbr_queue.run_worker(self.company.name)
        post.assert_not_called()
        self.assertEqual(self.queue_item(doc).status, "Pending")
        settings = frappe.get_doc(SETTINGS)
        settings.run_method("onload")
        self.assertIn("erp.example.com", settings.get_onload("copy_message"))
        # Tests are possible there.
        self.set_company(custom_fbr_mode="Sandbox Testing", custom_fbr_sandbox_token="sandbox-token")
        self.assertFalse(get_configuration_error(self.company.name))

    def test_the_copy_replaces_the_other_site(self):
        doc = self.invoice(submit=True)
        fbr_queue.queue_invoice(doc.doctype, doc.name)
        frappe.db.set_single_value(SETTINGS, "live_site", "erp.example.com")
        with self.set_user(self.user("Accounts Manager")):
            self.assertRaises(frappe.PermissionError, note_restored_database)
        self.assertEqual(note_restored_database(), 1)
        self.assertFalse(is_copy())
        # The other site may have sent it after the backup.
        item = self.queue_item(doc)
        self.assertEqual((item.status, item.failure_type), ("Failed", UNCONFIRMED))
        self.assertEqual(note_restored_database(), 0)

    def test_what_fbr_may_have_stays_in_the_queue(self):
        real, test = self.invoice(submit=True), self.invoice(submit=True)
        self.process(real, requests.ReadTimeout("slow"))
        self.process(test, requests.ReadTimeout("slow"))
        frappe.db.set_value("FBR Logs", {"document_name": test.name}, "sandbox", 1)
        self.set_company(custom_fbr_mode="Sandbox Testing")
        self.go_live()
        self.assertTrue(self.queue_item(real))
        self.assertFalse(self.queue_item(test))


class TestSetup(FBRTestCase):
    def steps(self):
        return {step["title"]: step["done"] for step in get_setup_steps(self.company.name)}

    def test_steps_until_the_company_is_live(self):
        steps = self.steps()
        self.assertTrue(steps["Tax ID"] and steps["Province"] and steps["Address"])
        self.assertTrue(steps["Enable FBR Digital Invoicing"] and steps["Sandbox Testing Token"])
        self.assertFalse(steps["Test Cases"] or steps["Go Live"])
        self.process(self.invoice(submit=True), fbr_answer())
        self.assertTrue(self.steps()["Test Cases"])

        guide = get_setup_guide()
        self.assertEqual((guide["company"], len(guide["steps"])), (self.company.name, len(steps)))
        self.go_live()
        self.assertTrue(self.steps()["Go Live"])
        self.assertEqual(get_setup_guide(), {})

    def test_items_without_data_are_counted(self):
        item = self._item(f"_FBR Bare {random_string(5)}", None, custom_hs_code=None)
        self.assertFalse(self.steps()["Items"])
        frappe.db.set_value("Item", {"disabled": 0}, "disabled", 1)
        self.assertTrue(self.steps()["Items"])
        frappe.db.set_value("Item", item, "disabled", 0)
        self.assertFalse(self.steps()["Items"])

    def test_everything_is_printed_with_the_qr_code(self):
        self.set_default_print_format("Sales Invoice", "Sales Invoice Return")
        self.assertFalse(self.steps()["Print Formats"])
        self.set_default_print_format("Sales Invoice", "FBR Sales Invoice")
        self.assertTrue(self.steps()["Print Formats"])

    def test_scenarios_that_the_sandbox_has_accepted(self):
        self.process(self.invoice(submit=True), fbr_answer())
        data = fbr_dashboard.get_dashboard(self.company.name)
        rows = data["scenarios"]["rows"]
        self.assertEqual([row["scenario"] for row in rows if row["accepted"]], ["SN001"])
        self.assertEqual(len(rows), 28)
        self.assertIsNone(data["allowance"])

    def test_going_live_starts_the_record(self):
        doc = self.invoice(submit=True)
        doc.db_set("posting_date", add_days(nowdate(), -3))
        self.process(doc, fbr_answer())
        self.assertEqual(getdate(get_reporting_start(self.company.name)), getdate(add_days(nowdate(), -3)))
        self.go_live()
        self.assertEqual(getdate(get_reporting_start(self.company.name)), getdate(nowdate()))
        self.assertIn("for real", json.dumps(frappe.get_message_log()))

    def test_buttons_of_the_whole_site_are_for_system_managers(self):
        def get_help():
            steps = get_setup_steps(self.company.name)
            return " ".join(step["help"] for step in steps if step["route"][-1] == SETTINGS)

        self.assertNotIn("Ask a System Manager", get_help())
        with self.set_user(self.user("Accounts Manager")):
            self.assertIn("Ask a System Manager", get_help())

    def test_connection_test(self):
        url = "fbr_e_invoicing.api.fbr_client.requests.get"
        for answer, ok, text in (
            ({"return_value": Mock(status_code=200)}, True, "accepts the Sandbox Testing token"),
            ({"return_value": Mock(status_code=401)}, False, "refused"),
            ({"return_value": Mock(status_code=500)}, False, "HTTP 500"),
            ({"side_effect": OFFLINE}, False, "could not be reached"),
        ):
            fbr_queue.pause(self.company.name, "x")
            with patch(url, **answer):
                result = fbr_client.test_connection(self.company.name)
            self.assertEqual((result["ok"], bool(fbr_queue.get_pause(self.company.name))), (ok, not ok))
            self.assertIn(text, result["message"])
        self.set_company(custom_fbr_mode="Production")
        self.assertIn("enter the Production token", fbr_client.test_connection(self.company.name)["message"])
