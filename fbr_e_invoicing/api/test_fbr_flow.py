import json
from unittest.mock import Mock, patch

import frappe
import requests
from frappe.utils import add_days, add_to_date, getdate, now_datetime, nowdate, random_string

from fbr_e_invoicing.api import fbr_print, fbr_queue, fbr_reference, fbr_submission
from fbr_e_invoicing.api.build_fbr_payload import build_fbr_payload, build_invoice_payload
from fbr_e_invoicing.api.fbr_correction import record_fbr_correction
from fbr_e_invoicing.api.fbr_precheck import check_payload
from fbr_e_invoicing.api.fbr_reference import normalise_province, normalise_tax_id, parse_rate
from fbr_e_invoicing.api.fbr_test_case import FBRTestCase, fbr_answer
from fbr_e_invoicing.api.fbr_tax import classify_tax_account
from fbr_e_invoicing.api.fbr_validation import validate_fbr_document
from fbr_e_invoicing.utils import (
    FBR_PRODUCTION_ENDPOINT,
    FBR_SANDBOX_ENDPOINT,
    _get_fbr_endpoint,
    _get_pral_token,
    get_endpoint_mode_error,
)


class TestFBRFlow(FBRTestCase):
    # ---------------------------------------------------------------- payload

    def test_standard_payload(self):
        payload = build_fbr_payload(self.invoice().name)
        item = payload["items"][0]
        self.assertEqual(payload["sellerNTNCNIC"], "1234567")
        self.assertEqual(payload["buyerProvince"], "SINDH")
        self.assertEqual(payload["scenarioId"], "SN001")
        self.assertEqual(payload["invoiceType"], "Sale Invoice")
        self.assertEqual((item["rate"], item["uoM"]), ("18%", "Numbers, pieces, units"))
        self.assertEqual(item["valueSalesExcludingST"], 200)
        self.assertEqual(item["salesTaxApplicable"], 36)
        self.assertEqual(item["totalValues"], 236)
        self.assertEqual(item["extraTax"], "")
        self.assertEqual(check_payload(payload)[0], [])

        doc = self.invoice()
        doc.items[0].description = "<p>Nuts &amp; bolts</p>"
        self.assertEqual(
            build_invoice_payload(doc)["items"][0]["productDescription"], "Nuts & bolts"
        )

    def test_other_taxes_are_reported_separately(self):
        doc = self.invoice(
            taxes=(
                ("GST 18%", 18),
                ("Further Tax 4%", 4),
                ("Extra Tax", 3),
                ("Federal Excise Duty (FED)", 5),
            )
        )
        item = build_invoice_payload(doc)["items"][0]
        self.assertEqual(item["rate"], "18%")
        self.assertEqual(item["salesTaxApplicable"], 36)
        self.assertEqual(item["furtherTax"], 8)
        self.assertEqual(item["extraTax"], 6)
        self.assertEqual(item["fedPayable"], 10)
        self.assertEqual(item["totalValues"], 260)

    def test_foreign_currency_is_converted(self):
        receivable = frappe.get_doc(
            doctype="Account",
            company=self.company.name,
            account_name="Debtors USD",
            parent_account=self.account("Accounts Receivable"),
            account_type="Receivable",
            account_currency="USD",
        ).insert()
        customer = self._party(
            "Customer", f"_FBR USD {random_string(5)}", tax_id="7654321", default_currency="USD"
        )
        self._address("Customer", customer)
        doc = self.invoice(
            customer=customer, currency="USD", conversion_rate=280, debit_to=receivable.name
        )
        item = build_invoice_payload(frappe.get_doc(doc.doctype, doc.name))["items"][0]
        self.assertEqual(item["valueSalesExcludingST"], 56000)
        self.assertEqual(item["salesTaxApplicable"], 10080)

    def test_third_schedule_uses_retail_price(self):
        name = self._item(
            f"_FBR MRP {random_string(5)}", "3rd Schedule Goods", custom_fbr_retail_price=150
        )
        row = {"item_code": name, "qty": 2, "rate": 100, "item_tax_template": self.template()}
        # Taxed on the selling price: FBR would reject this.
        errors = check_payload(build_invoice_payload(self.invoice(items=[row])))[0]
        self.assertIn("retail price", errors[0])

        doc = self.invoice(items=[row])
        doc.taxes[0].update({"charge_type": "Actual", "rate": 0, "tax_amount": 54})
        doc.save()
        payload = build_invoice_payload(doc)
        item = payload["items"][0]
        self.assertEqual(item["rate"], "18%")
        self.assertEqual(item["fixedNotifiedValueOrRetailPrice"], 300)
        self.assertEqual(item["salesTaxApplicable"], 54)
        self.assertEqual(check_payload(payload)[0], [])

    def test_quantity_follows_uom(self):
        frappe.db.set_value("HS Code", "0101.2100", "fbr_uom", "")
        row = {
            "item_code": self.item,
            "qty": 2,
            "uom": "Box",
            "conversion_factor": 12,
            "rate": 100,
            "item_tax_template": self.template(),
        }
        doc = self.invoice(items=[row])
        item = build_invoice_payload(doc)["items"][0]
        self.assertEqual((item["uoM"], item["quantity"]), ("Numbers, pieces, units", 24))

        frappe.db.set_value("HS Code", "0101.2100", "fbr_uom", "Box")
        item = build_invoice_payload(doc)["items"][0]
        self.assertEqual((item["uoM"], item["quantity"]), ("Box", 2))
        frappe.db.set_value("HS Code", "0101.2100", "fbr_uom", "")

    def test_normalisation(self):
        self.assertEqual(normalise_province("KYBER PAKHTUNKHWA"), "KHYBER PAKHTUNKHWA")
        self.assertEqual(normalise_province("In-State"), "")
        self.assertEqual(normalise_tax_id("35202-1234567-1"), "3520212345671")
        self.assertEqual(classify_tax_account(self.account("GST 18%")), "Sales Tax")
        self.assertEqual(
            classify_tax_account(self.account("Sales Tax Withheld by Customers")),
            "Sales Tax Withheld",
        )

    def test_fed_in_sales_tax_mode(self):
        name = self._item(f"_FBR FED {random_string(5)}", "Goods (FED in ST Mode)")
        doc = self.invoice(
            items=[{"item_code": name, "qty": 2, "rate": 100}],
            taxes=(("Federal Excise Duty (FED)", 8),),
        )
        item = build_invoice_payload(doc)["items"][0]
        self.assertEqual((item["rate"], item["salesTaxApplicable"]), ("8%", 16))
        self.assertEqual((item["fedPayable"], item["totalValues"]), (0, 216))

    def test_rates_that_are_not_a_percentage(self):
        self.assertEqual(parse_rate("18%"), (18, 0))
        self.assertEqual(parse_rate("18% along with rupees 60 per kilogram"), (18, 60))
        self.assertEqual(parse_rate("Rs.200"), (0, 200))
        self.assertIsNone(parse_rate("Exempt"))

        rate = "18% along with rupees 60 per kilogram"
        name = self._item(
            f"_FBR KClO3 {random_string(5)}", "Potassium Chlorate", custom_fbr_rate=rate
        )
        row = {"item_code": name, "qty": 2, "rate": 100, "item_tax_template": self.template()}
        doc = self.invoice(items=[row])
        doc.taxes[0].update({"charge_type": "Actual", "rate": 0, "tax_amount": 156})
        doc.save()
        payload = build_invoice_payload(doc)
        self.assertEqual(payload["items"][0]["rate"], rate)
        self.assertEqual(payload["items"][0]["salesTaxApplicable"], 156)
        self.assertEqual(check_payload(payload), ([], []))
        payload["items"][0]["salesTaxApplicable"] = 36
        self.assertIn("comes to 156", check_payload(payload)[1][0])

    def test_sale_types_are_spelled_like_fbr(self):
        def sale_type(name):
            item = self._item(f"_FBR {random_string(8)}", name)
            row = {"item_code": item, "qty": 1, "rate": 100, "item_tax_template": self.template()}
            return build_invoice_payload(self.invoice(items=[row]))["items"][0]["saleType"]

        self.assertEqual(
            sale_type("Goods as per SRO.297(I)/2023"), "Goods as per SRO.297(|)/2023"
        )
        with self.live({"transtypecode": [{"transactioN_TYPE_ID": 5, "transactioN_DESC": "Exempt Goods"}]}):
            fbr_reference.get_fbr_sale_type_name("exempt goods", self.company.name, True)
        # Cached now, so previews use it as well.
        self.assertEqual(sale_type("Exempt goods"), "Exempt Goods")

    def live(self, answers):
        def get(url, **kwargs):
            return Mock(status_code=200, json=lambda: answers[url.rsplit("/", 1)[1]])

        return patch("fbr_e_invoicing.api.fbr_reference.requests.get", side_effect=get)

    def test_rate_and_sro_lookup(self):
        answers = {
            "transtypecode": [{"transactioN_TYPE_ID": 5, "transactioN_DESC": "Goods at Reduced Rate"}],
            "provinces": [{"stateProvinceCode": 7, "stateProvinceDesc": "PUNJAB"}],
            "SaleTypeToRate": [{"ratE_ID": 413, "ratE_DESC": "5%", "ratE_VALUE": 5}],
            "SroSchedule": [{"srO_ID": 8, "srO_DESC": "EIGHTH SCHEDULE Table 1"}],
            "SROItem": [{"srO_ITEM_ID": 17853, "srO_ITEM_DESC": "50"}],
        }
        company = self.company.name
        with self.live(answers) as get:
            rates = fbr_reference.get_rates(company, "Goods at Reduced Rate - End Consumer")
            self.assertEqual(rates, [{"id": 413, "label": "5%"}])
            params = get.call_args.kwargs["params"]
            self.assertEqual((params["transTypeId"], params["originationSupplier"]), (5, 7))
            schedules = fbr_reference.get_sro_schedules(company, 413)
            self.assertEqual(schedules[0]["label"], "EIGHTH SCHEDULE Table 1")
            self.assertEqual(fbr_reference.get_sro_items(company, 8)[0]["label"], "50")

    def test_tax_ids_follow_the_specification(self):
        payload = build_invoice_payload(self.invoice())
        payload["buyerNTNCNIC"] = "123456789"
        self.assertEqual(check_payload(payload)[0], [])
        payload["sellerNTNCNIC"] = "123456789"
        errors = check_payload(payload)[0]
        self.assertEqual(len(errors), 2, errors)

    # ------------------------------------------------------------- validation

    def test_stacked_sales_taxes_are_blocked(self):
        doc = self.invoice(taxes=(("GST 18%", 18), ("Sales Service Tax 5%", 5)))
        self.assertRaisesRegex(frappe.ValidationError, "23.0%", doc.submit)
        result = validate_fbr_document(doc.doctype, doc.name)
        self.assertFalse(result["valid"])

    def test_posting_date_only_forced_for_fbr(self):
        yesterday = add_days(nowdate(), -1)
        values = {"posting_date": yesterday, "set_posting_time": 1, "submit": True}
        self.assertEqual(getdate(self.invoice(**values).posting_date), getdate(nowdate()))
        frappe.db.set_value("Company", self.company.name, "custom_fbr_enabled", 0)
        try:
            self.assertEqual(getdate(self.invoice(**values).posting_date), getdate(yesterday))
        finally:
            frappe.db.set_value("Company", self.company.name, "custom_fbr_enabled", 1)

    # ---------------------------------------------------------------- sending

    def test_accepted_invoice(self):
        doc = self.invoice(submit=True)
        post = self.process(doc, fbr_answer())
        self.assertEqual(post.call_args.args[0], FBR_SANDBOX_ENDPOINT)
        self.assertEqual(
            post.call_args.kwargs["headers"]["Authorization"], "Bearer sandbox-token"
        )
        self.assertEqual(doc.custom_fbr_status, "Valid")
        self.assertEqual(doc.custom_fbr_invoice_number, "7654321DI1")
        self.assertFalse(frappe.db.exists("FBR Queue", {"document_name": doc.name}))

        copy = frappe.copy_doc(doc, ignore_no_copy=False)
        self.assertFalse(copy.custom_fbr_invoice_number or copy.custom_fbr_status)
        self.assertRaises(frappe.ValidationError, doc.cancel)

    def test_rejected_invoice(self):
        doc = self.invoice(submit=True)
        self.process(doc, fbr_answer("Invalid"))
        self.assertEqual(doc.custom_fbr_status, "Invalid")
        self.assertFalse(doc.custom_fbr_invoice_number)

    def test_lost_answer_is_never_resent_automatically(self):
        for answer in (requests.ReadTimeout("slow"), fbr_answer(http_status=504, body={})):
            doc = self.invoice(submit=True)
            self.process(doc, answer)
            self.assertEqual(doc.custom_fbr_status, "Error")
            self.assertTrue(fbr_queue.is_unconfirmed(doc.doctype, doc.name))
            fbr_queue.recover_stuck_and_retryable_items()
            fbr_queue.retry_failed_items()
            self.assertTrue(fbr_queue.is_unconfirmed(doc.doctype, doc.name))
            result = fbr_submission.bulk_submit_invoices([doc.name])
            self.assertEqual(result["queued_count"], 0)

    def test_failed_connection_is_retried(self):
        doc = self.invoice(submit=True)
        self.process(doc, requests.ConnectTimeout("down"))
        self.assertFalse(fbr_queue.is_unconfirmed(doc.doctype, doc.name))
        result = fbr_queue.recover_stuck_and_retryable_items()
        self.assertEqual(result["failed_recovered"], 1)
        self.run_worker(doc, fbr_answer())
        self.assertEqual(doc.custom_fbr_status, "Valid")

    def test_error_after_acceptance_keeps_the_number(self):
        doc = self.invoice(submit=True)
        with patch(
            "fbr_e_invoicing.api.fbr_queue.frappe.delete_doc", side_effect=Exception("boom")
        ):
            self.process(doc, fbr_answer())
        self.assertEqual(doc.custom_fbr_status, "Valid")
        self.assertEqual(doc.custom_fbr_invoice_number, "7654321DI1")

    def test_outage_does_not_use_up_retries(self):
        doc = self.invoice(submit=True)
        self.process(doc, requests.ConnectTimeout("down"))
        for answer in [requests.ConnectTimeout("down"), fbr_answer(http_status=503, body={})] * 4:
            self.assertEqual(
                fbr_queue.recover_stuck_and_retryable_items()["failed_recovered"], 1
            )
            self.run_worker(doc, answer)
        fbr_queue.recover_stuck_and_retryable_items()
        self.run_worker(doc, fbr_answer())
        self.assertEqual(doc.custom_fbr_status, "Valid")

    def test_rejected_item_is_not_mistaken_for_success(self):
        # DI API v1.12, 4.1.5: the header says "00" although an item was rejected.
        doc = self.invoice(submit=True)
        body = {
            "dated": "2026-12-23 10:00:00",
            "validationResponse": {
                "statusCode": "00",
                "status": "invalid",
                "error": "",
                "invoiceStatuses": [
                    {
                        "itemSNo": "1",
                        "statusCode": "01",
                        "status": "Invalid",
                        "invoiceNo": None,
                        "errorCode": "0046",
                        "error": "Provide rate.",
                    }
                ],
            },
        }
        self.process(doc, fbr_answer(body=body))
        self.assertEqual(doc.custom_fbr_status, "Invalid")
        self.assertEqual(
            frappe.db.get_value("FBR Logs", {"document_name": doc.name}, "status"), "Invalid"
        )

    # ------------------------------------------------- returns and debit notes

    def make_return(self, doc, **values):
        from erpnext.controllers.sales_and_purchase_return import make_return_doc

        note = make_return_doc(doc.doctype, doc.name)
        qty = values.pop("qty", None)
        note.update(values)
        if qty:
            note.items[0].qty = qty
        note.insert()
        return note

    def return_posting(self, value):
        self.addCleanup(
            frappe.db.set_value,
            "Company",
            self.company.name,
            "custom_fbr_return_posting",
            "Do Not Post",
        )
        frappe.db.set_value("Company", self.company.name, "custom_fbr_return_posting", value)

    def test_returns_are_held_back_by_default(self):
        doc = self.invoice(submit=True)
        self.process(doc, fbr_answer())
        note = self.make_return(doc)
        note.submit()
        self.assertRaisesRegex(
            frappe.ValidationError,
            "Returns are not sent",
            fbr_queue.post_invoice_to_fbr,
            note.doctype,
            note.name,
        )
        self.assertFalse(frappe.db.exists("FBR Queue", {"document_name": note.name}))

    def test_return_refers_to_original(self):
        for setting, note_type in (
            ("Post as Debit Note", "Debit Note"),
            ("Post as Credit Note", "Credit Note"),
        ):
            self.return_posting(setting)
            doc = self.invoice(submit=True)
            self.assertRaisesRegex(
                frappe.ValidationError, "Reason for Note", self.make_return(doc).submit
            )
            note = self.make_return(doc, custom_fbr_note_reason="Return of goods", qty=-1)
            note.submit()
            self.assertRaisesRegex(
                frappe.ValidationError,
                "no FBR Invoice Number",
                fbr_queue.post_invoice_to_fbr,
                note.doctype,
                note.name,
            )

            self.process(doc, fbr_answer())
            post = self.process(note, fbr_answer(number="7654321DI2"))
            payload = post.call_args.kwargs["json"]
            self.assertEqual(payload["invoiceType"], note_type)
            self.assertEqual(payload["invoiceRefNo"], "7654321DI1")
            self.assertEqual(payload["items"][0]["quantity"], 1)
            self.assertEqual(payload["items"][0]["salesTaxApplicable"], 18)
            self.assertEqual(note.custom_fbr_invoice_number, "7654321DI2")

            other = self.make_return(doc, custom_fbr_note_reason="Return of goods", qty=-1)
            warnings = validate_fbr_document(other.doctype, other.name)["warnings"]
            self.assertTrue(any(note.name in warning for warning in warnings))

    def test_debit_note_raises_the_value(self):
        doc = self.invoice(submit=True)
        self.process(doc, fbr_answer())
        frappe.db.set_value(doc.doctype, doc.name, "posting_date", add_days(nowdate(), -181))
        note = self.invoice(
            is_debit_note=1,
            return_against=doc.name,
            custom_fbr_note_reason="Change in value of supply",
            items=[
                {
                    "item_code": self.item,
                    "qty": 0,
                    "rate": 50,
                    "item_tax_template": self.template(),
                }
            ],
        )
        payload = build_invoice_payload(note)
        self.assertEqual(payload["invoiceType"], "Debit Note")
        self.assertEqual(payload["items"][0]["quantity"], 0)
        self.assertEqual(payload["items"][0]["salesTaxApplicable"], 9)
        result = validate_fbr_document(note.doctype, note.name)
        self.assertTrue(result["valid"], result["errors"])
        self.assertIn("180 days", " ".join(result["warnings"]))

    # ---------------------------------------- corrections made in FBR's portal

    def reported_invoice(self, generated_on=None):
        doc = self.invoice(submit=True)
        self.process(doc, fbr_answer())
        doc.db_set("custom_fbr_datetime", generated_on or add_to_date(now_datetime(), hours=-1))
        return doc

    def correct(self, doc, correction, **values):
        record_fbr_correction(
            doc.doctype, doc.name, correction, str(now_datetime()), "Wrong quantity", **values
        )
        doc.reload()

    def amend(self, doc):
        # The desk copies "no copy" fields as well when amending.
        copy = frappe.copy_doc(doc, ignore_no_copy=True)
        copy.amended_from = doc.name
        copy.docstatus = 0
        return copy

    def test_cancelled_at_fbr(self):
        doc = self.reported_invoice()
        self.assertRaisesRegex(frappe.ValidationError, "portal before", doc.cancel)
        doc.reload()
        self.correct(doc, "Cancelled")
        self.assertRaisesRegex(
            frappe.ValidationError, "already recorded", self.correct, doc, "Edited"
        )
        log = frappe.get_last_doc("FBR Logs", {"document_name": doc.name, "status": "Cancelled"})
        self.assertEqual(json.loads(log.response_data)["reason"], "Wrong quantity")
        self.assertEqual(
            fbr_queue.post_invoice_to_fbr(doc.doctype, doc.name)["state"], "already_submitted"
        )
        doc.cancel()

        # The replacement is a new invoice for FBR.
        copy = self.amend(doc).insert()
        self.assertFalse(copy.custom_fbr_invoice_number or copy.custom_fbr_correction)
        copy.submit()
        self.process(copy, fbr_answer(number="7654321DI9"))
        self.assertEqual(copy.custom_fbr_invoice_number, "7654321DI9")

    def test_late_correction_needs_approval(self):
        doc = self.reported_invoice(add_to_date(now_datetime(), hours=-73))
        self.assertRaisesRegex(frappe.ValidationError, "Commissioner", doc.cancel)
        doc.reload()
        self.assertRaisesRegex(
            frappe.ValidationError, "Commissioner", self.correct, doc, "Cancelled"
        )
        self.correct(doc, "Cancelled", approval_reference="CIR/1")
        self.assertEqual(doc.custom_fbr_approval_reference, "CIR/1")

    def test_edited_at_fbr(self):
        doc = self.reported_invoice()
        self.correct(doc, "Edited")
        doc.cancel()

        copy = self.amend(doc)
        copy.items[0].qty = 1
        copy.insert()
        self.assertEqual(copy.custom_fbr_invoice_number, "7654321DI1")
        self.assertEqual(getdate(copy.posting_date), getdate(doc.posting_date))
        copy.submit()
        self.assertEqual(
            fbr_queue.post_invoice_to_fbr(copy.doctype, copy.name)["state"], "already_submitted"
        )
        self.assertRaisesRegex(frappe.ValidationError, "edited invoice", copy.cancel)
        copy.reload()
        self.assertRaisesRegex(
            frappe.ValidationError, "edited invoice", self.correct, copy, "Cancelled"
        )

        # FBR lets each item be edited once, so a second edit can follow.
        self.correct(copy, "Edited")
        copy.cancel()
        second = self.amend(copy).insert()
        second.submit()
        self.assertEqual(second.custom_fbr_invoice_number, "7654321DI1")
        self.assertEqual(second.custom_fbr_status, "Edited")

        other = self.amend(doc)
        other.customer = self._party("Customer", f"_FBR {random_string(5)}", tax_id="7654329")
        other.customer_address = ""
        self.assertRaisesRegex(frappe.ValidationError, "must stay the same", other.insert)

    def test_automatic_posting_is_optional(self):
        self.assertFalse(
            frappe.db.exists("FBR Queue", {"document_name": self.invoice(submit=True).name})
        )
        field = "custom_fbr_sales_invoice_posting"
        frappe.db.set_value("Company", self.company.name, field, "Automatic")
        try:
            doc = self.invoice(submit=True)
        finally:
            frappe.db.set_value("Company", self.company.name, field, "Manual")
        self.assertTrue(frappe.db.exists("FBR Queue", {"document_name": doc.name}))

        doc = self.invoice(submit=True)
        doc.is_created_using_pos = 1
        fbr_submission.submit_sales_invoice_on_submit(doc)
        self.assertTrue(frappe.db.exists("FBR Queue", {"document_name": doc.name}))

    def test_disabled_company_never_queues(self):
        doc = self.invoice(submit=True)
        frappe.db.set_value("Company", self.company.name, "custom_fbr_enabled", 0)
        try:
            self.assertRaises(
                frappe.ValidationError, fbr_queue.add_to_queue, doc.doctype, doc.name
            )
        finally:
            frappe.db.set_value("Company", self.company.name, "custom_fbr_enabled", 1)

    def test_validate_with_fbr_records_nothing(self):
        doc = self.invoice()
        with patch(
            "fbr_e_invoicing.api.fbr_submission.requests.post", return_value=fbr_answer()
        ) as post:
            result = fbr_submission.validate_with_fbr(doc.doctype, doc.name)
        self.assertTrue(result["valid"])
        self.assertTrue(post.call_args_list[0].args[0].endswith("/validateinvoicedata_sb"))
        doc.reload()
        self.assertFalse(doc.custom_fbr_status)

    def test_inactive_buyer_is_pointed_out(self):
        doc = self.invoice()
        inactive = Mock(status_code=200, json=lambda: {"status code": "01", "status": "In-Active"})
        with patch(
            "fbr_e_invoicing.api.fbr_submission.requests.post", side_effect=[fbr_answer(), inactive]
        ) as post:
            result = fbr_submission.validate_with_fbr(doc.doctype, doc.name)
        self.assertEqual(post.call_args.kwargs["json"]["regno"], "7654321")
        self.assertIn("Active Taxpayers List", result["warnings"][0])

    # ------------------------------------------------------ printing, records

    def test_qr_code(self):
        for number in ("7000007DI1747119701593", "3520212345671DI174711970159"):
            self.assertEqual(len(fbr_print._get_qr_modules(number)), 25)
        self.assertIn("width:1in", fbr_print.fbr_qr_code("7000007DI1747119701593"))
        self.assertTrue(fbr_print.fbr_qr_code("not an FBR number, but long enough to need more"))
        html = frappe.render_template(
            frappe.db.get_value("Web Template", "E-Invoice QR Code", "template"),
            {"values": {"qr_text": "7000007DI1747119701593"}},
        )
        self.assertIn("data:image/png;base64", html)
        self.assertNotIn("quickchart", html)

    def test_print_has_the_required_particulars(self):
        frappe.db.set_value(
            "Company", self.company.name, "custom_fbr_software_registration_no", "SW-42"
        )
        frappe.clear_document_cache("Company", self.company.name)
        frappe.db.set_value("Item", self.item, "custom_fbr_fed_sro_schedule_no", "FED-SRO-9")
        frappe.clear_document_cache("Item", self.item)
        self.addCleanup(frappe.db.set_value, "Item", self.item, "custom_fbr_fed_sro_schedule_no", "")
        doc = self.invoice(
            submit=True, taxes=(("GST 18%", 18), ("Federal Excise Duty (FED)", 5))
        )

        def html():
            return frappe.get_print(doc.doctype, doc.name, "FBR Sales Invoice", no_letterhead=1)

        self.assertIn("ISSUED IN OFFLINE MODE", html())
        self.process(doc, fbr_answer(number="7000007DI1747119701593"))
        self.addCleanup(frappe.db.set_value, "Customer", self.customer, "tax_id", "7654321")
        frappe.db.set_value("Customer", self.customer, "tax_id", "1111111")
        page = html()
        for text in (
            "7000007DI1747119701593",
            "data:image/png;base64",
            "DigitalInvoicingSystemLogo.png",
            "SW-42",
            self.company.name,
            "1 Main Road",
            "1234567",
            "7654321",
            getdate().strftime("%b-%Y"),
            "0101.2100",
            "Numbers, pieces, units",
            "18%",
            "36.00",
            "Federal Excise Duty (FED); 5%",
            "FED-SRO-9",
            "246.00",
        ):
            self.assertIn(text, page)
        # As reported, not as the customer looks today.
        self.assertNotIn("1111111", page)
        self.assertNotIn("OFFLINE", page)

    def test_print_works_without_fbr(self):
        frappe.db.set_value(
            "Company", self.company.name, {"custom_fbr_enabled": 0, "custom_fbr_mode": ""}
        )
        self.addCleanup(
            frappe.db.set_value,
            "Company",
            self.company.name,
            {"custom_fbr_enabled": 1, "custom_fbr_mode": "Sandbox Testing"},
        )
        doc = self.invoice(submit=True)
        page = frappe.get_print(doc.doctype, doc.name, "FBR Sales Invoice", no_letterhead=1)
        self.assertIn("SALES TAX INVOICE", page)
        self.assertNotIn("OFFLINE", page)
        page = frappe.get_print(
            doc.doctype, self.make_return(doc).name, "FBR Sales Invoice", no_letterhead=1
        )
        self.assertIn("CREDIT NOTE", page)

    def test_reported_invoices_stay_on_record(self):
        doc = self.invoice(submit=True)
        self.process(doc, fbr_answer())
        log = frappe.get_last_doc("FBR Logs", {"document_name": doc.name})
        self.assertRaises(frappe.ValidationError, log.save)
        self.assertRaisesRegex(frappe.ValidationError, "has to be kept", log.delete)
        log.db_set("submitted_at", add_to_date(now_datetime(), years=-7))
        log.delete()

    # ----------------------------------------------------- setup and security

    def test_token_and_endpoint_follow_mode(self):
        company = self.company.name
        self.assertEqual(_get_pral_token(company), "sandbox-token")
        stored = frappe.db.get_value("Company", company, "custom_fbr_sandbox_token")
        self.assertNotIn("sandbox", stored)
        frappe.db.set_value("Company", company, "custom_fbr_mode", "Production")
        try:
            self.assertEqual(_get_fbr_endpoint(company), FBR_PRODUCTION_ENDPOINT)
            self.assertEqual(_get_pral_token(company), "")
            frappe.db.set_value(
                "Company", company, "custom_fbr_api_endpoint", FBR_SANDBOX_ENDPOINT
            )
            self.assertTrue(get_endpoint_mode_error(company))
        finally:
            frappe.db.set_value(
                "Company",
                company,
                {"custom_fbr_mode": "Sandbox Testing", "custom_fbr_api_endpoint": None},
            )

    def test_endpoints_need_permission(self):
        doc = self.invoice(submit=True)
        user = f"fbr-{random_string(5)}@example.com"
        frappe.get_doc(
            doctype="User", email=user, first_name="FBR", send_welcome_email=0
        ).insert()
        with self.set_user(user):
            for method, args in (
                (fbr_queue.post_invoice_to_fbr, (doc.doctype, doc.name)),
                (fbr_queue.add_to_queue, (doc.doctype, doc.name)),
                (fbr_queue.process_queue, ()),
                (fbr_queue.retry_failed_items, ()),
                (fbr_submission.bulk_submit_invoices, ([doc.name],)),
                (fbr_submission.validate_with_fbr, (doc.doctype, doc.name)),
                (build_fbr_payload, (doc.name,)),
                (validate_fbr_document, (doc.doctype, doc.name)),
                (
                    record_fbr_correction,
                    (doc.doctype, doc.name, "Cancelled", str(now_datetime()), "x"),
                ),
                (fbr_reference.get_rates, (self.company.name, "Services")),
            ):
                self.assertRaises(frappe.PermissionError, method, *args)
        self.assertRaises(
            frappe.PermissionError, frappe.is_whitelisted, fbr_submission.submit_single_invoice
        )

    def test_status_report(self):
        from fbr_e_invoicing.fbr_e_invoicing.report.fbr_invoice_status.fbr_invoice_status import (
            execute,
        )

        rejected = self.invoice(submit=True)
        self.process(rejected, fbr_answer("Invalid"))
        waiting = self.invoice(submit=True)
        waiting.db_set("posting_date", add_days(nowdate(), -2))
        returned = self.make_return(waiting)
        returned.submit()
        filters = {"company": self.company.name, "to_date": nowdate()}
        report = execute({**filters, "from_date": add_days(nowdate(), -2)})
        rows = report[1]
        summary = {card["label"]: card["value"] for card in report[4]}
        self.assertEqual(summary["Waiting over 24 Hours"], 1)
        by_name = {row.name: row for row in rows}
        self.assertEqual(by_name[rejected.name].message, "Bad HS Code")
        self.assertEqual(by_name[waiting.name].fbr_status, "Not Posted")
        self.assertGreater(by_name[waiting.name].hours_waiting, 24)
        self.assertEqual(by_name[returned.name].fbr_status, "Return, Not Sent")
