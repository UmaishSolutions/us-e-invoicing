import json
from unittest.mock import patch

import frappe
import requests
from frappe.utils import cint, nowdate

from fbr_e_invoicing.api import fbr_client, fbr_dashboard, fbr_scenarios
from fbr_e_invoicing.api.build_fbr_payload import build_invoice_payload, get_name_at_fbr
from fbr_e_invoicing.api.fbr_precheck import check_payload
from fbr_e_invoicing.api.fbr_scenarios import (
    ACCEPTED,
    FAILED,
    NOT_SENT,
    REJECTED,
    TEST,
    get_evidence,
    get_examples,
    get_payload,
    get_required,
)
from fbr_e_invoicing.api.fbr_setup import get_setup_steps
from fbr_e_invoicing.api.fbr_test_case import FBRTestCase, fbr_answer
from fbr_e_invoicing.utils import read_data

STEEL = ["SN003", "SN004", "SN011"]


class ScenarioTestCase(FBRTestCase):
    def choose(self, *activities):
        """What the Company does, as chosen on its FBR tab"""
        company = frappe.get_doc("Company", self.company.name)
        company.custom_fbr_business_activities = []
        for business_activity, sector in activities:
            company.append(
                "custom_fbr_business_activities",
                {"business_activity": business_activity, "sector": sector},
            )
        company.save()

    def tests(self, *activities):
        self.choose(*activities)
        names = fbr_scenarios.make_tests(self.company.name)
        return {scenario: frappe.get_doc(TEST, name) for scenario, name in names.items()}

    def state(self, doc):
        doc.reload()
        return doc.status


class TestPreparation(ScenarioTestCase):
    def test_which_ones_fbr_wants(self):
        self.assertEqual(get_required(self.company.name), [f"SN{number:03}" for number in range(1, 29)])
        self.choose(("Manufacturer", "Steel"))
        self.assertEqual(get_required(self.company.name), STEEL)
        self.choose(("Manufacturer", "Steel"), ("Service Provider", "Services"))
        both = get_required(self.company.name)
        self.assertTrue({*STEEL, "SN018", "SN019"} <= set(both))
        self.assertEqual(both, sorted(set(both)))

    def test_every_activity_has_known_test_cases(self):
        data = read_data("scenarios")
        meta = frappe.get_meta(fbr_scenarios.ACTIVITY)
        for fieldname, options in (
            ("business_activity", list(data["business_activities"])),
            ("sector", list(data["business_activities"]["Manufacturer"])),
        ):
            self.assertEqual(meta.get_field(fieldname).options.split("\n"), options)
        for activity, sectors in data["business_activities"].items():
            for sector, scenarios in sectors.items():
                self.assertTrue(scenarios, (activity, sector))
                self.assertFalse(set(scenarios.split()) - set(data["scenarios"]), (activity, sector))

    def test_examples_look_like_invoices(self):
        """The same fields in the same order, and nothing in them that FBR is known to reject."""
        # The buyer in one of the examples has the number that this Company usually has in tests.
        self.set_company(tax_id="8885801")
        invoice = build_invoice_payload(self.invoice())
        tests = self.tests()
        self.assertEqual(list(tests), list(get_examples()))
        for scenario, doc in tests.items():
            payload = get_payload(doc)
            self.assertEqual(list(payload), list(invoice), scenario)
            self.assertEqual(list(payload["items"][0]), list(invoice["items"][0]), scenario)
            self.assertEqual(payload["scenarioId"], scenario)
            self.assertEqual(payload["invoiceDate"], nowdate())
            for field in ("sellerNTNCNIC", "sellerBusinessName", "sellerProvince", "sellerAddress"):
                self.assertEqual(payload[field], invoice[field], (scenario, field))
            # What is taught about the sale types on items goes for the examples as well.
            self.assertEqual(
                payload["items"][0]["saleType"].casefold().replace(" ", ""),
                get_name_at_fbr(doc.sale_type).casefold().replace(" ", ""),
                scenario,
            )
            # PRAL's own examples have no value where the retail price counts.
            if not doc.value:
                self.assertIn(scenario, ("SN008", "SN027", "SN028"))
                payload["items"][0]["valueSalesExcludingST"] = doc.retail_price
            self.assertEqual(check_payload(payload)[0], [], scenario)

    def test_added_once(self):
        first = self.tests(("Manufacturer", "Steel"))
        self.assertEqual(sorted(first), STEEL)
        self.assertEqual(first["SN003"].name, f"SN003-{self.company.abbr}")
        self.assertEqual((first["SN003"].status, first["SN003"].uom), (NOT_SENT, "MT"))
        self.assertEqual(fbr_scenarios.prepare_tests(self.company.name), 3)
        # What is no longer needed stays, with what FBR said about it.
        self.assertGreater(len(self.tests(("Retailer", "FMCG"))), 3)
        self.assertRaises(
            frappe.DuplicateEntryError,
            frappe.get_doc(doctype=TEST, company=self.company.name, scenario_id="SN003").insert,
        )
        self.assertRaisesRegex(
            frappe.ValidationError,
            "SN001 to SN028",
            frappe.get_doc(doctype=TEST, company=self.company.name, scenario_id="SN029").insert,
        )

    def test_own_values_until_the_example_is_wanted_again(self):
        doc = self.tests(("Manufacturer", "Steel"))["SN003"]
        doc.update({"hs_code": "7214.2010", "further_tax": 40, "sro_schedule_no": "X"})
        doc.save()
        item = get_payload(doc)["items"][0]
        self.assertEqual((item["hsCode"], item["furtherTax"], item["sroScheduleNo"]), ("7214.2010", 40, "X"))
        self.assertEqual(item["totalValues"], item["valueSalesExcludingST"] + item["salesTaxApplicable"] + 40)
        fbr_scenarios.use_example(doc.name)
        doc.reload()
        self.assertEqual((doc.hs_code, doc.further_tax, doc.sro_schedule_no), ("7214.1010", 0, None))


class TestSending(ScenarioTestCase):
    def test_accepted_and_rejected(self):
        tests = self.tests(("Manufacturer", "Steel"))
        doc = tests["SN003"]
        with self.fbr_says(fbr_answer("Invalid"), fbr_answer(number="1234567DI1747119701593")) as post:
            fbr_scenarios.send_test(doc.name)
            self.assertEqual(self.state(doc), REJECTED)
            self.assertIn("Bad HS Code", doc.message)
            self.assertEqual(get_evidence(self.company.name), {})
            fbr_scenarios.send_test(doc.name)
        self.assertEqual(self.state(doc), ACCEPTED)
        self.assertEqual((doc.fbr_invoice_number, doc.message), ("1234567DI1747119701593", None))
        self.assertTrue(post.call_args.args[0].endswith("/postinvoicedata_sb"))
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer sandbox-token")
        self.assertEqual(post.call_args.kwargs["json"], get_payload(doc))

        logs = frappe.get_all(
            "FBR Logs", filters={"document_name": doc.name}, fields=["*"], order_by="submitted_at"
        )
        self.assertEqual([log.status for log in logs], ["Invalid", "Success"])
        self.assertEqual({(log.sandbox, log.scenario_id) for log in logs}, {(1, "SN003")})
        found = get_evidence(self.company.name)["SN003"]
        self.assertEqual((found.document_name, found.fbr_invoice_number), (doc.name, doc.fbr_invoice_number))
        # The logs of the sandbox can be deleted before the Company goes live.
        frappe.db.delete("FBR Logs")
        self.assertEqual(get_evidence(self.company.name)["SN003"].document_name, doc.name)

    def test_connection_problems(self):
        doc = self.tests(("Manufacturer", "Steel"))["SN003"]
        for answer, text in (
            (requests.ConnectTimeout("slow"), "could not be reached"),
            (requests.ReadTimeout("slow"), "Send it again"),
            (fbr_answer(http_status=401, body={"message": "no"}), "refused the token"),
        ):
            with self.fbr_says(answer):
                fbr_scenarios.send_test(doc.name)
            self.assertEqual(self.state(doc), FAILED)
            self.assertIn(text, doc.message)
            self.assertNotIn("IRIS", doc.message)

    def test_checked_without_sending(self):
        doc = self.tests(("Manufacturer", "Steel"))["SN003"]
        with self.fbr_says(fbr_answer("Invalid")) as post:
            result = fbr_scenarios.check_test(doc.name)
        self.assertFalse(result["valid"])
        self.assertIn("Bad HS Code", result["errors"][0])
        self.assertTrue(post.call_args.args[0].endswith("/validateinvoicedata_sb"))
        self.assertEqual(self.state(doc), NOT_SENT)

    def test_all_in_the_background(self):
        self.choose(("Manufacturer", "Steel"))
        with patch.object(frappe, "enqueue") as enqueue:
            self.assertEqual(fbr_scenarios.send_tests(self.company.name), 3)
            names = enqueue.call_args.kwargs["names"]
            self.assertEqual(names, [f"{scenario}-{self.company.abbr}" for scenario in STEEL])
            with self.fbr_says(fbr_answer("Invalid"), fbr_answer(), fbr_answer()):
                fbr_scenarios.send_in_background(names)
            # Only what is left, unless somebody has chosen them.
            self.assertEqual(fbr_scenarios.send_tests(self.company.name), 1)
            self.assertEqual(enqueue.call_args.kwargs["names"], names[:1])
            self.assertEqual(fbr_scenarios.send_tests(self.company.name, names[1:]), 2)
            with patch("fbr_e_invoicing.api.fbr_scenarios.is_job_enqueued", return_value=True):
                fbr_scenarios.send_tests(self.company.name)
            self.assertEqual(enqueue.call_count, 3)

    def test_nothing_more_is_sent_if_nothing_gets_through(self):
        names = [doc.name for doc in self.tests(("Manufacturer", "Steel")).values()]
        with self.fbr_says(requests.ConnectTimeout("offline")) as post:
            fbr_scenarios.send_in_background(names)
        self.assertEqual(post.call_count, 1)
        self.assertEqual(
            [frappe.db.get_value(TEST, name, "status") for name in names], [FAILED, NOT_SENT, NOT_SENT]
        )

    def test_never_for_real(self):
        doc = self.tests(("Manufacturer", "Steel"))["SN003"]
        self.go_live()
        with self.fbr_says(fbr_answer()) as post:
            for method, argument in (
                (fbr_scenarios.send_test, doc.name),
                (fbr_scenarios.check_test, doc.name),
                (fbr_scenarios.send_tests, self.company.name),
            ):
                self.assertRaisesRegex(frappe.ValidationError, "test system", method, argument)
            fbr_scenarios.send_in_background([doc.name])
            # Even if the Mode changes in the last moment.
            result = fbr_client.send(self.company.name, get_payload(doc), sandbox_only=True)
        post.assert_not_called()
        self.assertEqual(result["failure_type"], fbr_client.CONFIG_ERROR)
        self.assertIn("for real", result["error"])
        self.assertEqual(self.state(doc), NOT_SENT)

    def test_who_may_send(self):
        doc = self.tests(("Manufacturer", "Steel"))["SN003"]
        # Undone with the test.
        frappe.set_user(self.user("Sales User"))  # nosemgrep
        for method, argument in (
            (fbr_scenarios.send_test, doc.name),
            (fbr_scenarios.check_test, doc.name),
            (fbr_scenarios.use_example, doc.name),
            (fbr_scenarios.prepare_tests, self.company.name),
            (fbr_scenarios.send_tests, self.company.name),
        ):
            self.assertRaises(frappe.PermissionError, method, argument)


class TestEvidence(ScenarioTestCase):
    def get_steps(self):
        return {step["title"]: step["done"] for step in get_setup_steps(self.company.name)}

    def test_setup_steps(self):
        self.assertFalse(self.get_steps()["Business Activity"] or self.get_steps()["Test Cases"])
        # Without an activity nobody knows how many are needed: one shows that it works.
        self.process(self.invoice(submit=True), fbr_answer())
        self.assertTrue(self.get_steps()["Test Cases"])

        names = [doc.name for doc in self.tests(("Manufacturer", "Steel")).values()]
        self.assertTrue(self.get_steps()["Business Activity"])
        self.assertFalse(self.get_steps()["Test Cases"])
        with self.fbr_says(fbr_answer()):
            fbr_scenarios.send_in_background(names)
        self.assertTrue(self.get_steps()["Test Cases"])

    def test_dashboard(self):
        self.choose(("Manufacturer", "Steel"))
        # An invoice counts like a test, also if FBR did not ask for its kind.
        self.process(self.invoice(submit=True), fbr_answer())
        overview = fbr_dashboard.get_dashboard(self.company.name)["scenarios"]
        self.assertEqual(
            [(row["scenario"], cint(row["required"]), cint(row["accepted"])) for row in overview["rows"]],
            [("SN001", 0, 1), ("SN003", 1, 0), ("SN004", 1, 0), ("SN011", 1, 0)],
        )
        self.assertTrue(overview["has_activities"] and overview["may_send"])
        self.assertFalse(overview["is_sending"])
        # It goes to the browser as it is.
        json.loads(frappe.as_json(overview))
        self.go_live()
        self.assertIsNone(fbr_dashboard.get_dashboard(self.company.name)["scenarios"])

    def test_software_declaration(self):
        tests = self.tests(("Manufacturer", "Steel"))
        with self.fbr_says(fbr_answer(number="1234567DI1747119701593")):
            fbr_scenarios.send_test(tests["SN003"].name)
        page = frappe.get_print("Company", self.company.name, "FBR Software Declaration")
        for text in ("1 of 3 test cases were accepted", "Manufacturer (Steel)", tests["SN003"].name):
            self.assertIn(text, page)

    def test_evidence_survives_the_test_data(self):
        self.assertIn(TEST, frappe.get_hooks("company_data_to_be_ignored"))
