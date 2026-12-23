import json
from unittest.mock import Mock, patch

import frappe
import requests
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, getdate, nowdate, random_string

from fbr_e_invoicing.api import fbr_queue, fbr_submission
from fbr_e_invoicing.api.build_fbr_payload import build_fbr_payload, build_invoice_payload
from fbr_e_invoicing.api.fbr_precheck import check_payload
from fbr_e_invoicing.api.fbr_reference import normalise_province, normalise_tax_id
from fbr_e_invoicing.api.fbr_tax import classify_tax_account
from fbr_e_invoicing.api.fbr_validation import validate_fbr_document
from fbr_e_invoicing.coa_setup.overrides.company import (
    setup_pakistan_tax_accounts_and_item_templates,
)
from fbr_e_invoicing.utils import (
    FBR_PRODUCTION_ENDPOINT,
    FBR_SANDBOX_ENDPOINT,
    _get_fbr_endpoint,
    _get_pral_token,
    create_fbr_sale_types,
    get_endpoint_mode_error,
    populate_provinces,
)

STANDARD = "Goods at standard rate (default) - Registered Buyer"


def fbr_answer(status="Valid", number="7654321DI1", http_status=200, body=None):
    if body is None:
        body = {
            "invoiceNumber": number if status == "Valid" else "",
            "dated": "2026-12-23 10:00:00",
            "validationResponse": {
                "statusCode": "00" if status == "Valid" else "01",
                "status": status,
                "error": "" if status == "Valid" else "Bad HS Code",
            },
        }
    return Mock(status_code=http_status, text=json.dumps(body), json=lambda: body)


class TestFBRFlow(IntegrationTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        suffix = random_string(5).upper()
        populate_provinces()
        create_fbr_sale_types()
        for province in ("PUNJAB", "SINDH"):
            if not frappe.db.exists("Tax Category", province):
                frappe.get_doc(doctype="Tax Category", title=province).insert()

        cls.company = frappe.get_doc(
            doctype="Company",
            company_name=f"_FBR {suffix}",
            abbr=suffix,
            country="Pakistan",
            default_currency="PKR",
            chart_of_accounts="Standard",
            tax_id="1234567-8",
            custom_province="PUNJAB",
            custom_fbr_enabled=1,
            custom_fbr_mode="Sandbox Testing",
            custom_fbr_sandbox_token="sandbox-token",
        ).insert()
        setup_pakistan_tax_accounts_and_item_templates(cls.company.name)
        cls.customer = cls._party("Customer", f"_FBR Buyer {suffix}", tax_id="7654321")
        cls._address("Customer", cls.customer)
        cls._address("Company", cls.company.name)

        if not frappe.db.exists("HS Code", "0101.2100"):
            frappe.get_doc(doctype="HS Code", code_number="0101.2100").insert()
        cls.item = cls._item(f"_FBR Item {suffix}", STANDARD)

    @classmethod
    def _party(cls, doctype, name, **values):
        return (
            frappe.get_doc(
                doctype=doctype,
                customer_name=name,
                customer_type="Company",
                custom_province="SINDH",
                **values,
            )
            .insert()
            .name
        )

    @classmethod
    def _address(cls, doctype, name):
        frappe.get_doc(
            doctype="Address",
            address_title=name,
            address_type="Billing",
            address_line1="1 Main Road",
            city="Lahore",
            country="Pakistan",
            is_primary_address=1,
            links=[{"link_doctype": doctype, "link_name": name}],
        ).insert()

    @classmethod
    def _item(cls, name, sale_type, **values):
        return (
            frappe.get_doc(
                doctype="Item",
                item_code=name,
                item_group=frappe.db.get_value("Item Group", {"is_group": 0}),
                stock_uom="Nos",
                is_stock_item=0,
                custom_hs_code="0101.2100",
                custom_sale_type=sale_type,
                **values,
            )
            .insert()
            .name
        )

    def setUp(self):
        frappe.set_user("Administrator")
        frappe.db.delete("FBR Queue")
        # No live lookups unless a test asks for them.
        patcher = patch(
            "fbr_e_invoicing.api.build_fbr_payload.get_live_registration_type",
            return_value=None,
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch("fbr_e_invoicing.api.fbr_reference.requests.get", side_effect=requests.Timeout)
        patcher.start()
        self.addCleanup(patcher.stop)
        # Jobs are run by hand through `process`.
        patcher = patch("fbr_e_invoicing.api.fbr_queue._enqueue_queue_item")
        patcher.start()
        self.addCleanup(patcher.stop)
        # The worker commits once FBR accepts an invoice; tests must roll back.
        patcher = patch.object(frappe.db, "commit")
        patcher.start()
        self.addCleanup(patcher.stop)

    def account(self, name):
        return frappe.db.get_value(
            "Account", {"company": self.company.name, "account_name": name}
        )

    def template(self, title="FBR Standard GST 18%"):
        return frappe.db.get_value(
            "Item Tax Template", {"company": self.company.name, "title": title}
        )

    def invoice(self, items=None, taxes=(("GST 18%", 18),), submit=False, **values):
        doc = frappe.get_doc(
            {
                "doctype": "Sales Invoice",
                "company": self.company.name,
                "customer": self.customer,
                "currency": "PKR",
                "posting_date": nowdate(),
                "due_date": nowdate(),
                "tax_category": "SINDH",
                "custom_province": "PUNJAB",
                "items": items
                or [
                    {
                        "item_code": self.item,
                        "qty": 2,
                        "rate": 100,
                        "item_tax_template": self.template(),
                    }
                ],
                "taxes": [
                    {
                        "charge_type": "On Net Total",
                        "account_head": self.account(name),
                        "description": name,
                        "rate": rate,
                    }
                    for name, rate in taxes
                ],
                **values,
            }
        )
        doc.insert()
        if submit:
            doc.submit()
        return doc

    def process(self, doc, answer):
        """Queue `doc` and run the worker against a fake FBR answer."""
        fbr_queue.post_invoice_to_fbr(doc.doctype, doc.name)
        return self.run_worker(doc, answer)

    def run_worker(self, doc, answer):
        name = frappe.db.get_value("FBR Queue", {"document_name": doc.name})
        frappe.db.set_value("FBR Queue", name, "status", "Processing")
        options = (
            {"side_effect": answer} if isinstance(answer, Exception) else {"return_value": answer}
        )
        with patch("fbr_e_invoicing.api.fbr_submission.requests.post", **options) as post:
            fbr_queue._process_single_queue_item(name)
        doc.reload()
        return post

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

    def test_return_refers_to_original(self):
        from erpnext.controllers.sales_and_purchase_return import make_return_doc

        doc = self.invoice(submit=True)
        early = make_return_doc(doc.doctype, doc.name)
        early.insert()
        early.submit()
        self.assertRaisesRegex(
            frappe.ValidationError,
            "no FBR Invoice Number",
            fbr_queue.post_invoice_to_fbr,
            early.doctype,
            early.name,
        )

        self.process(doc, fbr_answer())
        post = self.process(early, fbr_answer(number="7654321DI2"))
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["invoiceType"], "Debit Note")
        self.assertEqual(payload["invoiceRefNo"], "7654321DI1")
        self.assertEqual(payload["items"][0]["quantity"], 2)
        self.assertEqual(payload["items"][0]["salesTaxApplicable"], 36)
        self.assertEqual(early.custom_fbr_invoice_number, "7654321DI2")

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
        self.assertTrue(post.call_args.args[0].endswith("/validateinvoicedata_sb"))
        doc.reload()
        self.assertFalse(doc.custom_fbr_status)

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
        rows = execute(
            {"company": self.company.name, "from_date": nowdate(), "to_date": nowdate()}
        )[1]
        by_name = {row.name: row for row in rows}
        self.assertEqual(by_name[rejected.name].message, "Bad HS Code")
        self.assertEqual(by_name[waiting.name].fbr_status, "Not Posted")
