import json
from unittest.mock import Mock, patch

import frappe
import requests
from frappe.utils import (
    add_days,
    add_to_date,
    get_datetime,
    getdate,
    now_datetime,
    nowdate,
    random_string,
)

from fbr_e_invoicing.api import fbr_client, fbr_print, fbr_queue, fbr_reference, fbr_submission
from fbr_e_invoicing.api.build_fbr_payload import (
    build_invoice_payload,
    get_not_reportable_reason,
    get_payload_preview,
)
from fbr_e_invoicing.api.fbr_correction import RESULT_FIELDS, record_fbr_correction
from fbr_e_invoicing.api.fbr_dashboard import get_dashboard, get_notices
from fbr_e_invoicing.api.fbr_precheck import check_payload
from fbr_e_invoicing.api.fbr_reference import normalise_province, normalise_tax_id, parse_rate
from fbr_e_invoicing.api.fbr_retail_price import is_offered
from fbr_e_invoicing.api.fbr_setup import get_setup_guide
from fbr_e_invoicing.api.fbr_status import (
    get_fbr_status,
    get_invoice,
    get_invoice_number,
    is_reported,
)
from fbr_e_invoicing.api.fbr_tax import classify_tax_account
from fbr_e_invoicing.api.fbr_test_case import STANDARD, FBRTestCase, fbr_answer
from fbr_e_invoicing.api.fbr_validation import (
    force_today_posting_date,
    get_messages,
    validate_fbr_document,
)
from fbr_e_invoicing.master_data import start_sync
from fbr_e_invoicing.pakistan_tax_setup import create_missing
from fbr_e_invoicing.patches.v1_8.clear_copied_results import execute as clear_copied_results
from fbr_e_invoicing.utils import (
    FBR_PRODUCTION_ENDPOINT,
    FBR_SANDBOX_ENDPOINT,
    get_endpoint,
    get_endpoint_mode_error,
    get_token,
)


class TestFBRFlow(FBRTestCase):
    # ---------------------------------------------------------------- payload

    def test_standard_payload(self):
        payload = get_payload_preview("Sales Invoice", self.invoice().name)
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
        self.assertEqual(build_invoice_payload(doc)["items"][0]["productDescription"], "Nuts & bolts")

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
        # A cent of tax is 2.80 rupees, so ERPNext's rounding is more than a rupee.
        row = {"item_code": self.item, "qty": 1, "rate": 10.03, "item_tax_template": self.template()}
        try:
            doc = self.invoice(
                items=[row], customer=customer, currency="USD", conversion_rate=280, debit_to=receivable.name
            )
        except frappe.ValidationError as error:
            # Early releases of version 16 take this rounding for a mistake and refuse the invoice.
            self.assertIn("Item Wise Tax Details", str(error))
        else:
            self.assertEqual(doc.taxes[0].base_tax_amount, 506.8)
            self.assertEqual(get_messages(doc)[0], [])
        doc = self.invoice(customer=customer, currency="USD", conversion_rate=280, debit_to=receivable.name)
        item = build_invoice_payload(frappe.get_doc(doc.doctype, doc.name))["items"][0]
        self.assertEqual(item["valueSalesExcludingST"], 56000)
        self.assertEqual(item["salesTaxApplicable"], 10080)

    def test_third_schedule_uses_retail_price(self):
        name = self._item(f"_FBR MRP {random_string(5)}", "3rd Schedule Goods", custom_fbr_retail_price=150)
        row = {"item_code": name, "qty": 2, "rate": 100, "item_tax_template": self.template()}
        if not is_offered():
            # Taxed on the selling price: FBR would reject this. Later versions of ERPNext can do
            # better, see test_fbr_retail_price.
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

    def test_other_unit_of_the_item(self):
        """Sold in pieces, but FBR wants kilograms for this HS Code."""
        frappe.db.set_value("HS Code", "0101.2100", "fbr_uom", "KG")
        self.addCleanup(frappe.db.set_value, "HS Code", "0101.2100", "fbr_uom", "")
        name = self._item(
            f"_FBR Sack {random_string(5)}", STANDARD, uoms=[{"uom": "Kg", "conversion_factor": 0.02}]
        )
        doc = self.invoice(items=[{"item_code": name, "qty": 2, "rate": 100}])
        item = build_invoice_payload(doc)["items"][0]
        self.assertEqual((item["uoM"], item["quantity"]), ("KG", 100))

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

    def test_sales_tax_on_the_value_with_fed(self):
        """Section 2(46) of the Sales Tax Act: excise duty is part of the value of a supply."""
        doc = self.invoice(taxes=(("Federal Excise Duty (FED)", 10),))
        doc.append(
            "taxes",
            {
                "charge_type": "On Previous Row Total",
                "row_id": 1,
                "account_head": self.account("GST 18%"),
                "description": "GST",
                "rate": 18,
            },
        )
        doc.items[0].item_tax_template = None
        doc.save()
        item = build_invoice_payload(doc)["items"][0]
        self.assertEqual((item["fedPayable"], item["salesTaxApplicable"], item["rate"]), (20, 39.6, "18%"))
        errors, warnings = get_messages(doc)
        self.assertEqual(errors, [])
        self.assertIn("value with FED", " ".join(warnings))

    def test_sales_tax_withheld_by_the_customer(self):
        """FBR takes all of it or nothing, error 0008."""
        for withheld, told in ((36, 36), (7.2, 0)):
            with self.subTest(withheld=withheld):
                doc = self.invoice()
                doc.append(
                    "taxes",
                    {
                        "charge_type": "Actual",
                        "account_head": self.account("Sales Tax Withheld by Customers"),
                        "description": "Withheld",
                        "tax_amount": -withheld,
                    },
                )
                doc.save()
                self.assertEqual(build_invoice_payload(doc)["items"][0]["salesTaxWithheldAtSource"], told)
                _errors, warnings = get_messages(doc)
                self.assertEqual("only be told that all or nothing" in " ".join(warnings), not told)

    def test_taxes_of_an_invoice_that_is_submitted_at_once(self):
        """An API client can insert and submit in one step, so the rows have no names yet."""
        doc = self.invoice()
        values = frappe.copy_doc(doc).as_dict()
        for row in [*values["items"], *values["taxes"]]:
            row.pop("name", None)
        new = frappe.get_doc({**values, "docstatus": 1}).insert()
        self.assertEqual(new.docstatus, 1)
        self.assertEqual((new.items[0].custom_tax_rate, new.items[0].custom_tax_amount), (18, 36))
        self.assertEqual(build_invoice_payload(new)["items"][0]["salesTaxApplicable"], 36)

    def test_rates_that_are_not_a_percentage(self):
        self.assertEqual(parse_rate("18%"), (18, 0))
        self.assertEqual(parse_rate("18% along with rupees 60 per kilogram"), (18, 60))
        self.assertEqual(parse_rate("Rs.200"), (0, 200))
        self.assertIsNone(parse_rate("Exempt"))

        rate = "18% along with rupees 60 per kilogram"
        name = self._item(f"_FBR KClO3 {random_string(5)}", "Potassium Chlorate", custom_fbr_rate=rate)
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

        self.assertEqual(sale_type("Goods as per SRO.297(I)/2023"), "Goods as per SRO.297(|)/2023")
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

    def test_lookups_pause_after_a_timeout(self):
        company = self.company.name
        url = "fbr_e_invoicing.api.fbr_reference.requests.get"
        with patch(url, side_effect=requests.Timeout) as get:
            for sale_type in ("Goods at Reduced Rate", "Exempt Goods"):
                self.assertRaisesRegex(
                    frappe.ValidationError, "unavailable", fbr_reference.get_rates, company, sale_type
                )
            get.assert_called_once()
        address = "https://gw.fbr.gov.pk/{0}/v1/x"
        self.assertTrue(fbr_reference._are_lookups_paused(address.format("pdi"), company))
        # The other service, and the other Companies, go on.
        self.assertFalse(fbr_reference._are_lookups_paused(address.format("dist"), company))
        self.assertFalse(fbr_reference._are_lookups_paused(address.format("pdi"), "Other"))

    def test_tax_ids_follow_the_specification(self):
        payload = build_invoice_payload(self.invoice())
        payload["buyerNTNCNIC"] = "123456789"
        self.assertEqual(check_payload(payload)[0], [])
        payload["sellerNTNCNIC"] = "123456789"
        errors = check_payload(payload)[0]
        self.assertEqual(len(errors), 2, errors)

    def test_buyer_with_an_identity_card_is_not_registered(self):
        def buyer(**values):
            customer = self._party("Customer", f"_FBR {random_string(6)}", **values)
            payload = build_invoice_payload(self.invoice(customer=customer))
            return payload["buyerNTNCNIC"], payload["buyerRegistrationType"]

        self.assertEqual(buyer(), ("", "Unregistered"))
        self.assertEqual(buyer(nic="35202-1234567-1"), ("3520212345671", "Unregistered"))
        self.assertEqual(buyer(ntn="7654321-8"), ("7654321", "Registered"))
        # Sole proprietors are registered with their identity card number.
        self.assertEqual(
            buyer(nic="35202-1234567-1", custom_fbr_registration_type="Registered"),
            ("3520212345671", "Registered"),
        )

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

    def test_due_dates_follow_the_posting_date(self):
        last_week = add_days(nowdate(), -7)
        values = {"posting_date": last_week, "set_posting_time": 1, "submit": True}
        doc = self.invoice(due_date=add_days(last_week, 2), **values)
        # Nothing is due before the invoice.
        self.assertEqual(getdate(doc.due_date), getdate(nowdate()))
        doc = self.invoice(due_date=add_days(nowdate(), 5), **values)
        self.assertEqual(getdate(doc.due_date), getdate(add_days(nowdate(), 5)))

        term = frappe.get_doc(
            doctype="Payment Term",
            payment_term_name=f"_FBR {random_string(5)}",
            invoice_portion=100,
            due_date_based_on="Day(s) after invoice date",
            credit_days=30,
        ).insert()
        template = frappe.get_doc(
            doctype="Payment Terms Template",
            template_name=term.name,
            terms=[
                {
                    "payment_term": term.name,
                    "invoice_portion": 100,
                    "due_date_based_on": term.due_date_based_on,
                    "credit_days": 30,
                }
            ],
        ).insert()
        doc = self.invoice(payment_terms_template=template.name, due_date=None, **values)
        expected = getdate(add_days(nowdate(), 30))
        self.assertEqual((getdate(doc.due_date), getdate(doc.payment_schedule[0].due_date)), (expected,) * 2)

        # So does the last day for a discount.
        draft = self.invoice(payment_terms_template=template.name, due_date=None)
        draft.posting_date = last_week
        draft.payment_schedule[0].update(
            {
                "discount": 2,
                "discount_date": add_days(last_week, 10),
                "discount_validity_based_on": "Day(s) after invoice date",
                "discount_validity": 10,
            }
        )
        force_today_posting_date(draft)
        self.assertEqual(getdate(draft.payment_schedule[0].discount_date), getdate(add_days(nowdate(), 10)))

    def test_exchange_rate_of_another_day(self):
        doc = self.invoice()
        doc.update({"currency": "USD", "conversion_rate": 280, "posting_date": add_days(nowdate(), -7)})
        frappe.clear_messages()
        force_today_posting_date(doc)
        self.assertIn("exchange rate 280", json.dumps(frappe.get_message_log()))
        frappe.clear_messages()
        # It is dated today now.
        force_today_posting_date(doc)
        self.assertEqual(frappe.get_message_log(), [])

    # ---------------------------------------------------------------- sending

    def test_accepted_invoice(self):
        doc = self.invoice(submit=True)
        post = self.process(doc, fbr_answer())
        self.assertEqual(post.call_args.args[0], FBR_SANDBOX_ENDPOINT)
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer sandbox-token")
        self.assertEqual(doc.custom_fbr_status, "Valid")
        self.assertEqual(doc.custom_fbr_invoice_number, "7654321DI1")
        self.assertFalse(frappe.db.exists("FBR Queue", {"document_name": doc.name}))

        copy = frappe.copy_doc(doc, ignore_no_copy=False)
        self.assertFalse(copy.custom_fbr_invoice_number or copy.custom_fbr_status)

    def test_copy_does_not_take_over_the_number(self):
        doc = self.invoice(submit=True)
        self.process(doc, fbr_answer())
        # What server scripts and Frappe's API do. The desk leaves the number out.
        copy = frappe.copy_doc(doc)
        self.assertEqual(copy.custom_fbr_invoice_number, "7654321DI1")
        copy.submit()
        self.assertFalse(copy.custom_fbr_invoice_number or copy.custom_fbr_status)
        self.process(copy, fbr_answer(number="7654321DI2"))
        self.assertEqual(copy.custom_fbr_invoice_number, "7654321DI2")

        # Reported by the system that was used before.
        number = self.fbr_number()
        imported = self.invoice(custom_fbr_invoice_number=number, custom_fbr_status="Valid")
        self.assertEqual(imported.custom_fbr_invoice_number, number)
        # With a made-up number the sale would count as reported.
        with self.assertRaisesRegex(frappe.ValidationError, "not an FBR Invoice Number"):
            self.invoice(custom_fbr_invoice_number="7654321DI3", custom_fbr_status="Valid")

    def test_upgrade_removes_copied_numbers(self):
        self.go_live()
        first, doc, duplicate = (self.invoice(submit=True) for _index in range(3))
        draft = self.invoice()
        self.process(doc, fbr_answer())
        result = {fieldname: doc.get(fieldname) for fieldname in RESULT_FIELDS}
        # The record of what FBR accepted counts, not which invoice is older.
        copies = (first, duplicate, draft)
        for copy in copies:
            copy.db_set(result)
        # Without a record, the first one had the number already in another system.
        imported, copy_of_imported = self.invoice(submit=True), self.invoice(submit=True)
        for other in (imported, copy_of_imported):
            other.db_set({"custom_fbr_invoice_number": "7654321DI3", "custom_fbr_status": "Valid"})
        copy_of_imported.db_set("creation", add_to_date(now_datetime(), hours=1), update_modified=False)
        # The Sales Invoice for the sales of a shift copied the status of one of them.
        merged = self.invoice(submit=True)
        merged.db_set({"is_consolidated": 1, "custom_fbr_status": "Error", "custom_fbr_response": "{}"})

        clear_copied_results()
        for copy in (*copies, copy_of_imported, merged):
            copy.reload()
            self.assertFalse(is_reported(copy))
            self.assertFalse(any(copy.get(fieldname) for fieldname in RESULT_FIELDS))
        comment = frappe.get_last_doc("Comment", {"reference_name": draft.name, "comment_type": "Info"})
        self.assertIn("7654321DI1", comment.content)
        self.assertIn(doc.name, comment.content)
        for other, number in ((doc, "7654321DI1"), (imported, "7654321DI3")):
            other.reload()
            self.assertEqual(other.custom_fbr_invoice_number, number)
        draft.submit()
        self.process(draft, fbr_answer(number="7654321DI2"))
        self.assertEqual(draft.custom_fbr_invoice_number, "7654321DI2")

    def test_results_of_the_test_system_do_not_count(self):
        doc = self.invoice(submit=True)
        self.process(doc, fbr_answer())
        self.assertEqual((doc.custom_fbr_sandbox, is_reported(doc)), (1, True))
        log = frappe.get_last_doc("FBR Logs", {"document_name": doc.name})
        self.assertEqual((log.company, log.sandbox, log.scenario_id), (doc.company, 1, "SN001"))
        self.assertEqual(get_fbr_status(doc), "Valid")
        page = frappe.get_print(doc.doctype, doc.name, "FBR Sales Invoice", no_letterhead=1)
        self.assertIn("NOT A TAX INVOICE", page.upper())

        self.go_live()
        self.assertFalse(is_reported(doc))
        self.assertEqual((get_fbr_status(doc), get_invoice_number(doc)), ("Not Posted", ""))
        post = self.process(doc, fbr_answer(number="1234567DI1747119701593"))
        self.assertEqual(post.call_args.args[0], FBR_PRODUCTION_ENDPOINT)
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer live-token")
        self.assertNotIn("scenarioId", post.call_args.kwargs["json"])
        self.assertEqual(
            (doc.custom_fbr_invoice_number, doc.custom_fbr_sandbox), ("1234567DI1747119701593", 0)
        )
        log = frappe.get_last_doc("FBR Logs", {"document_name": doc.name})
        self.assertEqual((log.sandbox, log.scenario_id), (0, None))
        self.assertRaises(frappe.ValidationError, doc.cancel)

    def test_tests_can_be_cancelled(self):
        doc = self.invoice(submit=True)
        self.process(doc, fbr_answer())
        doc.cancel()
        self.assertEqual(doc.docstatus, 2)

    def test_rejected_invoice(self):
        doc = self.invoice(submit=True)
        self.process(doc, fbr_answer("Invalid"))
        self.assertEqual(doc.custom_fbr_status, "Invalid")
        self.assertFalse(doc.custom_fbr_invoice_number)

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
        self.assertEqual(frappe.db.get_value("FBR Logs", {"document_name": doc.name}, "status"), "Invalid")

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
            self.assertRaisesRegex(frappe.ValidationError, "Reason for Note", self.make_return(doc).submit)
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
        self.go_live()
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
        self.assertRaisesRegex(frappe.ValidationError, "already recorded", self.correct, doc, "Edited")
        log = frappe.get_last_doc("FBR Logs", {"document_name": doc.name, "status": "Cancelled"})
        self.assertEqual(json.loads(log.response_data)["reason"], "Wrong quantity")
        self.assertEqual(fbr_queue.post_invoice_to_fbr(doc.doctype, doc.name)["state"], "already_submitted")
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
        self.assertRaisesRegex(frappe.ValidationError, "Commissioner", self.correct, doc, "Cancelled")
        self.correct(doc, "Cancelled", approval_reference="CIR/1")
        self.assertEqual(doc.custom_fbr_approval_reference, "CIR/1")

    def test_clock_of_the_user_may_be_a_little_ahead(self):
        doc = self.reported_invoice()

        def correct(minutes):
            time = str(add_to_date(now_datetime(), minutes=minutes))
            record_fbr_correction(doc.doctype, doc.name, "Cancelled", time, "Wrong quantity")

        self.assertRaisesRegex(frappe.ValidationError, "and now", correct, 60)
        correct(5)
        doc.reload()
        self.assertLessEqual(get_datetime(doc.custom_fbr_corrected_on), now_datetime())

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
        self.assertEqual(fbr_queue.post_invoice_to_fbr(copy.doctype, copy.name)["state"], "already_submitted")
        self.assertRaisesRegex(frappe.ValidationError, "edited invoice", copy.cancel)
        copy.reload()
        self.assertRaisesRegex(frappe.ValidationError, "edited invoice", self.correct, copy, "Cancelled")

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

        # The upgrade knows these copies of the number from others.
        clear_copied_results()
        for amended in (copy, second):
            self.assertEqual(get_invoice(doc.doctype, amended.name).custom_fbr_invoice_number, "7654321DI1")

    def cancel_only_here(self, doc):
        """Possible while FBR is switched off."""
        self.set_company(custom_fbr_enabled=0)
        doc.reload()
        doc.cancel()
        self.set_company(custom_fbr_enabled=1)

    def get_notices(self):
        return [
            notice["text"] for notice in get_notices(self.company.name) if "still valid" in notice["text"]
        ]

    def test_replacement_waits_for_the_cancellation_at_fbr(self):
        doc = self.reported_invoice()
        self.assertEqual(self.get_notices(), [])
        self.cancel_only_here(doc)
        self.assertIn("Sales Invoice: 1 cancelled", self.get_notices()[0])
        copy = self.amend(doc).insert().submit()
        self.assertFalse(self.queue_item(copy))
        self.assertRaisesRegex(
            frappe.ValidationError, doc.name, fbr_queue.post_invoice_to_fbr, copy.doctype, copy.name
        )
        # An invoice in between changes nothing.
        self.cancel_only_here(copy)
        second = self.amend(copy).insert().submit()
        self.assertIn(doc.name, get_not_reportable_reason(second))

        self.correct(doc, "Cancelled")
        self.assertEqual(self.get_notices(), [])
        self.process(second, fbr_answer(number="7654321DI9"))
        self.assertEqual(second.custom_fbr_invoice_number, "7654321DI9")

    def test_edit_recorded_after_amending(self):
        doc = self.reported_invoice()
        self.cancel_only_here(doc)
        copy = self.amend(doc).insert().submit()
        self.cancel_only_here(copy)
        second = self.amend(copy).insert()
        self.correct(doc, "Edited", corrected_value=50)
        for amended, correction in ((copy, "Edited"), (second, None)):
            amended.reload()
            self.assertEqual(amended.custom_fbr_invoice_number, "7654321DI1")
            self.assertEqual(amended.custom_fbr_status, "Edited")
            self.assertEqual(amended.custom_fbr_correction, correction)
        # The limit of the month counts the edit once.
        self.assertEqual((doc.custom_fbr_corrected_value, copy.custom_fbr_corrected_value), (50, 0))
        self.assertEqual(self.get_notices(), [])
        second.submit()
        self.assertEqual(
            fbr_queue.post_invoice_to_fbr(second.doctype, second.name)["state"], "already_submitted"
        )
        self.assertRaisesRegex(frappe.ValidationError, "edited invoice", second.cancel)

    def test_edit_cannot_change_the_customer(self):
        doc = self.reported_invoice()
        self.cancel_only_here(doc)
        copy = self.amend(doc)
        copy.customer = self._party("Customer", f"_FBR {random_string(5)}", tax_id="7654329")
        copy.customer_address = ""
        copy.insert()
        self.assertRaisesRegex(frappe.ValidationError, copy.name, self.correct, doc, "Edited")

    def test_tests_do_not_stop_a_replacement(self):
        doc = self.invoice(submit=True)
        self.process(doc, fbr_answer())
        doc.cancel()
        copy = self.amend(doc).insert().submit()
        self.process(copy, fbr_answer(number="7654321DI2"))
        self.assertEqual(copy.custom_fbr_invoice_number, "7654321DI2")

    def test_validate_with_fbr_records_nothing(self):
        doc = self.invoice()
        with self.fbr_says(fbr_answer()) as post:
            result = fbr_submission.validate_with_fbr(doc.doctype, doc.name)
        self.assertTrue(result["valid"])
        self.assertTrue(post.call_args_list[0].args[0].endswith("/validateinvoicedata_sb"))
        doc.reload()
        self.assertFalse(doc.custom_fbr_status)

    def test_inactive_buyer_is_pointed_out(self):
        doc = self.invoice()
        inactive = Mock(status_code=200, json=lambda: {"status code": "01", "status": "In-Active"})
        with self.fbr_says(fbr_answer(), inactive) as post:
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
        frappe.db.set_value("Company", self.company.name, "custom_fbr_software_registration_no", "SW-42")
        frappe.clear_document_cache("Company", self.company.name)
        frappe.db.set_value("Item", self.item, "custom_fbr_fed_sro_schedule_no", "FED-SRO-9")
        frappe.clear_document_cache("Item", self.item)
        self.addCleanup(frappe.db.set_value, "Item", self.item, "custom_fbr_fed_sro_schedule_no", "")
        doc = self.invoice(submit=True, taxes=(("GST 18%", 18), ("Federal Excise Duty (FED)", 5)))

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
            "Nos/pcs/units",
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
        frappe.db.set_value("Company", self.company.name, {"custom_fbr_enabled": 0, "custom_fbr_mode": ""})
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
        page = frappe.get_print(doc.doctype, self.make_return(doc).name, "FBR Sales Invoice", no_letterhead=1)
        self.assertIn("CREDIT NOTE", page)

    # ----------------------------------------------------- setup and security

    def test_token_and_endpoint_follow_mode(self):
        company = self.company.name
        self.assertEqual(get_token(company), "sandbox-token")
        stored = frappe.db.get_value("Company", company, "custom_fbr_sandbox_token")
        self.assertNotIn("sandbox", stored)
        frappe.db.set_value("Company", company, "custom_fbr_mode", "Production")
        try:
            self.assertEqual(get_endpoint(company), FBR_PRODUCTION_ENDPOINT)
            self.assertEqual(get_token(company), "")
            frappe.db.set_value("Company", company, "custom_fbr_api_endpoint", FBR_SANDBOX_ENDPOINT)
            self.assertTrue(get_endpoint_mode_error(company))
        finally:
            frappe.db.set_value(
                "Company",
                company,
                {"custom_fbr_mode": "Sandbox Testing", "custom_fbr_api_endpoint": None},
            )

    def test_endpoints_need_permission(self):
        doc = self.invoice(submit=True)
        user = self.user()
        with self.set_user(user):
            for method, args in (
                (fbr_queue.post_invoice_to_fbr, (doc.doctype, doc.name)),
                (fbr_queue.add_to_queue, (doc.doctype, doc.name)),
                (fbr_submission.validate_with_fbr, (doc.doctype, doc.name)),
                (
                    fbr_submission.record_fbr_invoice_number,
                    (doc.doctype, doc.name, "1234567DI1747119701593", str(now_datetime())),
                ),
                (get_payload_preview, (doc.doctype, doc.name)),
                (get_dashboard, (doc.company,)),
                (fbr_client.test_connection, (doc.company,)),
                (create_missing, (doc.company,)),
                (start_sync, ()),
                (validate_fbr_document, (doc.doctype, doc.name)),
                (
                    record_fbr_correction,
                    (doc.doctype, doc.name, "Cancelled", str(now_datetime()), "x"),
                ),
                (fbr_reference.get_rates, (self.company.name, "Services")),
            ):
                self.assertRaises(frappe.PermissionError, method, *args)
            result = fbr_queue.post_invoices_to_fbr(doc.doctype, [doc.name])
            self.assertEqual((result["queued"], len(result["skipped"])), ([], 1))
            self.assertEqual(get_setup_guide(), {})
        self.assertRaises(frappe.PermissionError, frappe.is_whitelisted, fbr_submission.submit_single_invoice)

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
        accepted = self.invoice(submit=True)
        self.process(accepted, fbr_answer())
        missing = execute({**filters, "from_date": add_days(nowdate(), -2), "only_missing": 1})[1]
        self.assertEqual({row.name for row in missing}, {rejected.name, waiting.name})
        self.assertEqual(by_name[rejected.name].message, "Bad HS Code")
        self.assertEqual(by_name[waiting.name].fbr_status, "Not Posted")
        self.assertGreater(by_name[waiting.name].hours_waiting, 24)
        self.assertEqual(by_name[returned.name].fbr_status, "Return, Not Sent")
