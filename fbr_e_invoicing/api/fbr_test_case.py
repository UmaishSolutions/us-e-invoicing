"""Company, customer, item and fake FBR answers shared by the FBR tests."""

import json
from unittest.mock import Mock, patch

import frappe
import requests
from frappe.tests import IntegrationTestCase
from frappe.utils import nowdate, random_string

from fbr_e_invoicing.api import fbr_queue
from fbr_e_invoicing.coa_setup.overrides.company import (
    setup_pakistan_tax_accounts_and_item_templates,
)
from fbr_e_invoicing.utils import create_fbr_sale_types, populate_provinces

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


class FBRTestCase(IntegrationTestCase):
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
        frappe.cache.delete_keys("fbr_")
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
