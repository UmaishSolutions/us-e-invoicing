import json
from unittest.mock import Mock, patch

import frappe
import requests
from frappe.utils import add_days, nowdate, random_string

from fbr_e_invoicing import master_data
from fbr_e_invoicing.api import fbr_client, fbr_reference
from fbr_e_invoicing.api.fbr_dashboard import get_notices
from fbr_e_invoicing.api.fbr_queue import is_unconfirmed, resume
from fbr_e_invoicing.api.fbr_setup import get_setup_steps
from fbr_e_invoicing.api.fbr_status import VALID
from fbr_e_invoicing.api.fbr_submission import validate_with_fbr
from fbr_e_invoicing.api.fbr_test_case import FBRTestCase, LiveTestCase, fbr_answer
from fbr_e_invoicing.fbr_e_invoicing.doctype.fbr_integrator import fbr_integrator
from fbr_e_invoicing.patches.v1_18 import create_integrators, rename_api_endpoint
from fbr_e_invoicing.utils import (
    FBR_GATEWAY,
    FBR_PRODUCTION_ENDPOINT,
    FBR_SANDBOX_ENDPOINT,
    get_configuration_error,
    get_endpoint,
    get_integrator,
)

BASE = "https://api.example.com"
REQUESTS = "fbr_e_invoicing.api.fbr_client.requests"


def to_request(payload):
    return {"document": payload, "source": "ERPNext"}


def to_fbr_answer(answer):
    return {"invoiceNumber": answer["number"], "validationResponse": {"statusCode": "00", "status": "Valid"}}


class IntegratorTestCase:
    """For the test classes below: their Company has an integrator."""

    def use_integrator(self, **values):
        doc = frappe.get_doc(
            {
                "doctype": "FBR Integrator",
                "integrator_name": f"_FBR Integrator {random_string(6)}",
                "production_url": f"{BASE}/live",
                "production_check_url": f"{BASE}/live/check",
                "sandbox_url": f"{BASE}/test",
                "sandbox_check_url": f"{BASE}/test/check",
                "lookup_url": f"{BASE}/fbr/",
                "key_header": "X-API-Key",
                "key_prefix": "",
                **values,
            }
        ).insert()
        self.set_company(custom_fbr_integrator=doc.name)
        return doc


class TestFBRIntegrator(IntegratorTestCase, FBRTestCase):
    # --------------------------------------------------------------- sending

    def test_invoices_go_to_the_integrator(self):
        self.use_integrator(more_headers="X-Client-Id: 42\n X-Source: ERPNext ")
        doc = self.invoice(submit=True)
        post = self.process(doc, fbr_answer())
        self.assertEqual(doc.custom_fbr_status, VALID)
        self.assertEqual(post.call_args.args[0], f"{BASE}/test")
        self.assertEqual(
            post.call_args.kwargs["headers"],
            {"X-Client-Id": "42", "X-Source": "ERPNext", "X-API-Key": "sandbox-token"},
        )
        self.assertEqual(post.call_args.kwargs["json"]["sellerNTNCNIC"], "1234567")
        self.set_company(custom_fbr_mode="Production")
        self.assertEqual(get_endpoint(self.company.name), f"{BASE}/live")

    def test_check_never_goes_where_invoices_are_recorded(self):
        integrator = self.use_integrator()
        doc = self.invoice()
        with self.fbr_says(fbr_answer(number="")) as post:
            self.assertTrue(validate_with_fbr(doc.doctype, doc.name)["valid"])
        self.assertEqual(post.call_args_list[0].args[0], f"{BASE}/test/check")

        integrator.sandbox_check_url = ""
        integrator.save()
        with self.fbr_says(fbr_answer()) as post:
            result = validate_with_fbr(doc.doctype, doc.name)
        self.assertNotIn(f"{BASE}/test", [call.args[0] for call in post.call_args_list])
        self.assertFalse(result["valid"])
        self.assertIn("so it was not sent", result["errors"][0])

        # Straight to FBR both addresses are known.
        self.set_company(custom_fbr_integrator=None)
        with self.fbr_says(fbr_answer(number="")) as post:
            validate_with_fbr(doc.doctype, doc.name)
        self.assertEqual(
            post.call_args_list[0].args[0],
            FBR_SANDBOX_ENDPOINT.replace("postinvoicedata", "validateinvoicedata"),
        )

    def test_answer_of_fbr_inside_the_answer_of_the_integrator(self):
        integrator = self.use_integrator(answer_field="data.fbr")
        valid = fbr_answer(number="1234567DI1747119701593").json()
        rejected = fbr_answer("Invalid").json()
        for answer, status in ((valid, "Valid"), (json.dumps(valid), "Valid"), (rejected, "Invalid")):
            doc = self.invoice(submit=True)
            whole = {"success": status == "Valid", "data": {"fbr": answer, "id": 7}}
            self.process(doc, fbr_answer(body=whole))
            self.assertEqual(doc.custom_fbr_status, status)
            saved = json.loads(doc.custom_fbr_response)
            self.assertEqual(saved["integratorAnswer"], whole)
        # What FBR says counts, also if the integrator sends an error code with it.
        row = {"itemSNo": "1", "statusCode": "01", "status": "Invalid", "error": "Bad HS Code"}
        rejected["validationResponse"]["invoiceStatuses"] = [row]
        for answer, code, status in (
            (rejected, 400, "Invalid"),
            (rejected, 500, "Invalid"),
            (valid, 500, "Valid"),
        ):
            doc = self.invoice(submit=True)
            whole = {"message": "See FBR's answer", "data": {"fbr": json.dumps(answer)}}
            self.process(doc, fbr_answer(http_status=code, body=whole))
            self.assertEqual(doc.custom_fbr_status, status)
            rows = json.loads(doc.custom_fbr_response)["validationResponse"].get("invoiceStatuses") or []
            self.assertEqual([row["rowInERPNext"] for row in rows], [1] if status == "Invalid" else [])
        # It says itself that something is wrong, and has nothing from FBR.
        for answer in ({"success": False, "message": "Try later"}, {"data": {"fbr": "<html>"}}, {"data": 1}):
            self.assertEqual(integrator.get_fbr_answer(answer), answer)

    def test_failures_of_the_integrator(self):
        """FBR may have an invoice that got lost there. So it is never sent again without being asked to."""
        integrator = self.use_integrator(answer_field="fbr")
        for answer, failure_type, text in (
            (fbr_answer(http_status=500, body={"message": "Saved"}), "unconfirmed", "HTTP 500"),
            (fbr_answer(body={"success": False, "message": "Timeout"}), "unconfirmed", "Timeout"),
            (fbr_answer(http_status=503, body={}), "service_unavailable", "answered with HTTP 503"),
            (fbr_answer(http_status=401, body={"message": "No key"}), "unauthorized", "No key"),
            (fbr_answer(http_status=422, body={"message": "No items"}), "http_validation_error", "No items"),
            (requests.ConnectTimeout("offline"), "network_error", "could not be reached"),
            (requests.ReadTimeout("slow"), "unconfirmed", "did not answer in time"),
        ):
            with self.fbr_says(answer):
                result = fbr_client.send(self.company.name, {"items": []})
            self.assertEqual(result["failure_type"], failure_type, text)
            self.assertIn(text, result["error"])
            if failure_type in ("service_unavailable", "unauthorized", "network_error"):
                self.assertTrue(result["error"].startswith(integrator.name), result["error"])
        # FBR itself records nothing when it answers with 500.
        self.set_company(custom_fbr_integrator=None)
        with self.fbr_says(fbr_answer(http_status=500, body={})):
            self.assertEqual(fbr_client.send(self.company.name, {})["failure_type"], "http_error")

    def test_other_app_translates_for_an_integrator(self):
        integrator = self.use_integrator()
        methods = {"request": [f"{__name__}.to_request"], "answer": [f"{__name__}.to_fbr_answer"]}
        get_hooks = frappe.get_hooks

        def get_with_format(hook=None, *args, **kwargs):
            if hook == fbr_integrator.FORMATS_HOOK:
                return {integrator.name: methods}
            return get_hooks(hook, *args, **kwargs)

        doc = self.invoice(submit=True)
        with patch.object(frappe, "get_hooks", get_with_format):
            post = self.process(doc, fbr_answer(body={"number": "1234567DI1747119701593"}))
        self.assertEqual(doc.custom_fbr_invoice_number, "1234567DI1747119701593")
        self.assertEqual(post.call_args.kwargs["json"]["source"], "ERPNext")

        # It does not know this answer. The invoice may be at FBR, and people can read what came back.
        doc = self.invoice(submit=True)
        with patch.object(frappe, "get_hooks", get_with_format):
            self.process(doc, fbr_answer(body={"reference": "A-17"}))
        self.assertFalse(doc.custom_fbr_invoice_number)
        self.assertTrue(is_unconfirmed(doc.doctype, doc.name))
        log = frappe.get_last_doc("FBR Logs", {"document_name": doc.name})
        self.assertIn("A-17", log.response_data)

    def test_address_is_missing(self):
        integrator = self.use_integrator(production_url="", production_check_url="")
        self.assertEqual(get_configuration_error(self.company.name), "")
        self.set_company(custom_fbr_mode="Production", custom_fbr_production_token="x")
        self.assertIn(
            f"{integrator.name} has no address for Production", get_configuration_error(self.company.name)
        )
        self.set_company(custom_fbr_mode="")
        self.assertIn("choose the Mode", get_configuration_error(self.company.name))

    def test_nothing_is_sent_before_the_site_is_updated(self):
        """Background jobs use the new code at once, and the address is still in the field of before."""
        self.use_integrator()
        doc = self.invoice(submit=True)
        has_column = frappe.db.has_column
        with patch.object(
            frappe.db,
            "has_column",
            side_effect=lambda doctype, field: field != "custom_fbr_integrator"
            and has_column(doctype, field),
        ):
            post = self.process(doc, fbr_answer())
        post.assert_not_called()
        item = self.queue_item(doc)
        self.assertEqual((item.status, item.retry_count), ("Pending", 0))
        self.assertIn("run bench migrate", item.error_message)

        resume(self.company.name)
        post = self.send(doc, fbr_answer())
        self.assertEqual(post.call_args.args[0], f"{BASE}/test")
        self.assertEqual(doc.custom_fbr_status, VALID)

    # --------------------------------------------------------------- lookups

    def test_lookups_go_through_the_integrator(self):
        integrator = self.use_integrator()
        company = self.company.name
        answer = Mock(status_code=200, json=lambda: {"REGISTRATION_TYPE": "Registered"})
        with patch("fbr_e_invoicing.api.fbr_reference.requests.post", return_value=answer) as post:
            result = fbr_reference.get_live_registration_type("7654321", company)
        self.assertEqual(result, "Registered")
        self.assertEqual(post.call_args.args[0], f"{BASE}/fbr/dist/v1/Get_Reg_Type")
        self.assertEqual(post.call_args.kwargs["headers"]["X-API-Key"], "sandbox-token")

        rows = Mock(status_code=200, json=lambda: [{"hS_CODE": "0101.2100", "description": "Horses"}])
        with (
            patch.object(master_data, "get_company_with_token", return_value=company),
            patch("fbr_e_invoicing.master_data.requests.get", return_value=rows) as get,
        ):
            self.assertIn("1 at FBR", master_data.sync_hs_codes())
        self.assertEqual(get.call_args.args[0], f"{BASE}/fbr/pdi/v1/itemdesccode")

        # Without an address nobody is asked, FBR neither: it would refuse the key of the integrator.
        integrator.lookup_url = ""
        integrator.save()
        frappe.cache.delete_keys("fbr_")
        with (
            patch("fbr_e_invoicing.api.fbr_reference.requests.post") as post,
            patch("fbr_e_invoicing.api.fbr_reference.requests.get") as get,
        ):
            self.assertIsNone(fbr_reference.get_live_registration_type("7654321", company))
            self.assertEqual(fbr_reference.get_live_document_types(company), [])
            self.assertEqual(fbr_reference.get_hs_code_uoms("0101.2100", company, allow_remote=True), [])
            post.assert_not_called()
            get.assert_not_called()
        self.assertRaisesRegex(
            frappe.ValidationError, "no Address for Lookups", fbr_reference.get_document_types, company
        )

    def test_connection(self):
        integrator = self.use_integrator()
        company = self.company.name

        def ask(method, code):
            answer = {"return_value": Mock(status_code=code)}
            if isinstance(code, Exception):
                answer = {"side_effect": code}
            with patch(f"{REQUESTS}.{method}", **answer) as request:
                return fbr_client.ask_whether_reachable(company), request

        result, request = ask("get", 200)
        self.assertTrue(result["ok"])
        self.assertIn(f"{integrator.name} accepts the Sandbox Testing token", result["message"])
        self.assertEqual(request.call_args.args[0], f"{BASE}/fbr/pdi/v1/provinces")

        # An empty invoice, where none is recorded.
        integrator.lookup_url = ""
        integrator.save()
        for code, ok in ((200, True), (400, True), (422, True), (401, False), (404, False), (500, False)):
            result, request = ask("post", code)
            self.assertEqual(result["ok"], ok, code)
            self.assertEqual(request.call_args.args[0], f"{BASE}/test/check")
        self.assertFalse(ask("post", requests.ConnectTimeout())[0]["ok"])

        integrator.sandbox_check_url = ""
        integrator.save()
        result, request = ask("post", 200)
        self.assertFalse(result["ok"])
        self.assertIn("no address for a question", result["message"])
        request.assert_not_called()

    # ---------------------------------------------------------------- record

    def test_what_can_be_entered(self):
        for values, message in (
            ({"production_url": "http://api.example.com/live"}, "has to begin with https"),
            ({"sandbox_check_url": f"{BASE}/live"}, "A check needs another one"),
            ({"key_header": "X-API-Key: 1"}, "enter only its name"),
            ({"more_headers": "X-One: 1\nTwo"}, "More Headers, line 2"),
        ):
            with self.assertRaisesRegex(frappe.ValidationError, message):
                self.use_integrator(**values)
        # The program of an integrator can run on the same server.
        for host in ("localhost:8524", "192.168.1.20"):
            doc = self.use_integrator(production_url=f"http://{host}/post", production_check_url="")
            self.assertEqual(doc.get_address(production=True), f"http://{host}/post")
        frappe.clear_messages()
        self.use_integrator(sandbox_url=f"{BASE}/live")
        self.assertIn("only the token tells", frappe.get_message_log()[-1]["message"])
        self.assertRaises(frappe.LinkExistsError, get_integrator(self.company.name).delete)

    def test_setup_step(self):
        def get_step(title):
            return next(step for step in get_setup_steps(self.company.name) if title in step["title"])

        self.assertIn("PRAL", get_step("Token")["help"])
        self.assertTrue(get_step("Licensed Integrator")["done"])
        integrator = self.use_integrator()
        self.assertIn(integrator.name, get_step("Token")["help"])

    def test_end_of_a_licence(self):
        integrator = self.use_integrator()
        for days, text in (
            (-1, "You have 90 days to move"),
            (10, "Ask whether FBR has renewed it"),
            (99, ""),
        ):
            integrator.license_valid_until = add_days(nowdate(), days)
            integrator.save()
            texts = [row["text"] for row in get_notices(self.company.name) if "licence" in row["text"]]
            self.assertEqual(len(texts), bool(text))
            self.assertIn(text, " ".join(texts))

    # -------------------------------------------------- what it gets on paper

    def test_software_declaration(self):
        self.use_integrator(license_no="DI-LIC-9", contact_person="Support Desk")
        outlet = frappe.get_doc(
            doctype="FBR Outlet",
            outlet_name=f"_FBR Shop {random_string(5)}",
            company=self.company.name,
            terminals=[{"terminal_id": "T-1", "host_name": "till-1", "mac_address": "00-1a-2b-3c-4d-5e"}],
        ).insert()
        self.assertEqual(outlet.terminals[0].mac_address, "00:1A:2B:3C:4D:5E")
        outlet.terminals[0].mac_address = "00-1a"
        self.assertRaisesRegex(frappe.ValidationError, "12 digits", outlet.save)

        page = frappe.get_print("Company", self.company.name, "FBR Software Declaration")
        self.assertIn("conceal, delete, alter or withhold sales", page)
        self.assertNotIn("test cases were accepted", page)
        doc = self.invoice(submit=True)
        self.process(doc, fbr_answer(number="1234567DI1747119701593"))
        page = frappe.get_print("Company", self.company.name, "FBR Software Declaration")
        for text in (
            "DI-LIC-9",
            "Support Desk",
            "Pak Compliance",
            "till-1",
            "00:1A:2B:3C:4D:5E",
            "1 of 28 test cases were accepted",
            "SN001",
            doc.name,
            "1234567DI1747119701593",
        ):
            self.assertIn(text, page)

    # ---------------------------------------------------------------- upgrade

    def upgrade(self, address, mode):
        frappe.db.set_value(
            "Company",
            self.company.name,
            {"custom_fbr_integrator": address, "custom_fbr_mode": mode},
            update_modified=False,
        )
        rename_api_endpoint.execute()
        create_integrators.execute()
        frappe.clear_document_cache("Company", self.company.name)
        return get_integrator(self.company.name)

    def test_upgrade_keeps_the_address(self):
        integrator = self.upgrade("https://gate.example.com/di/postinvoicedata/", "Production")
        self.assertEqual(integrator.name, "gate.example.com")
        self.assertEqual(integrator.production_url, "https://gate.example.com/di/postinvoicedata")
        self.assertEqual(integrator.production_check_url, "https://gate.example.com/di/validateinvoicedata")
        self.assertEqual((integrator.sandbox_url or "", integrator.lookup_url), ("", FBR_GATEWAY))
        self.assertEqual(integrator.get_headers("abc"), {"Authorization": "Bearer abc"})
        # Another Company uses the same one for its tests, and a third one something else there.
        test = self.upgrade("https://gate.example.com/di/postinvoicedata_sb", "Sandbox Testing")
        self.assertEqual((test.name, bool(test.production_url)), ("gate.example.com", True))
        other = self.upgrade("https://gate.example.com/send", "Sandbox Testing")
        self.assertEqual((other.name, other.sandbox_check_url or ""), ("gate.example.com 2", ""))
        # Once more changes nothing.
        create_integrators.execute()
        self.assertEqual(get_integrator(self.company.name).name, "gate.example.com 2")

    def test_upgrade_with_an_address_of_fbr(self):
        self.assertIsNone(self.upgrade(FBR_SANDBOX_ENDPOINT, "Sandbox Testing"))
        self.assertEqual(get_endpoint(self.company.name), FBR_SANDBOX_ENDPOINT)
        # It did not fit the Mode, so nothing was sent. It must not start by itself now.
        self.assertTrue(self.upgrade(FBR_SANDBOX_ENDPOINT, "Production"))
        self.assertEqual(get_endpoint(self.company.name), "")
        self.assertTrue(get_configuration_error(self.company.name))
        self.assertTrue(self.upgrade(FBR_PRODUCTION_ENDPOINT, "Sandbox Testing"))
        self.assertEqual(get_endpoint(self.company.name), "")

    def test_upgrade_renames_the_column(self):
        with (
            patch.object(
                frappe.db,
                "has_column",
                side_effect=lambda _doctype, field: field == "custom_fbr_api_endpoint",
            ),
            patch.object(frappe.db, "rename_column") as rename,
        ):
            rename_api_endpoint.execute()
        rename.assert_called_once_with("Company", "custom_fbr_api_endpoint", "custom_fbr_integrator")
        with patch.object(frappe.db, "rename_column") as rename:
            rename_api_endpoint.execute()
        rename.assert_not_called()


class TestIntegratorSupport(IntegratorTestCase, LiveTestCase):
    def test_staff_learn_whom_to_ask(self):
        from fbr_e_invoicing.api.fbr_incident import check_incidents

        self.use_integrator(support_phone="+92 21 1234567", support_email="help@example.com")
        self.set_company(custom_fbr_report_after=0)
        doc = self.invoice(submit=True)
        self.process(doc, requests.ConnectTimeout("offline"))
        check_incidents()
        messages = " ".join(call.kwargs["message"] for call in self.sendmail.call_args_list)
        self.assertIn("+92 21 1234567, help@example.com", messages)
