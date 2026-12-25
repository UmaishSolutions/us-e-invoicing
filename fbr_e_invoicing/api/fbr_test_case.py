"""Company, customer, item and fake FBR answers shared by the FBR tests."""

import json
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

import frappe
import requests
from erpnext.accounts.utils import get_fiscal_year
from erpnext.setup.setup_wizard.setup_wizard import setup_complete
from frappe.tests import IntegrationTestCase
from frappe.utils import (
    add_months,
    get_datetime,
    get_system_timezone,
    getdate,
    now_datetime,
    nowdate,
    random_string,
)

from fbr_e_invoicing.api import fbr_queue
from fbr_e_invoicing.master_data import create_fixed_lists

STANDARD = "Goods at standard rate (default) - Registered Buyer"


def before_tests():
    """A new site needs what the setup wizard creates. This is its first Company."""
    if frappe.get_all("Company", limit=1):
        return
    year = getdate().year
    setup_complete(
        frappe._dict(
            company_name="_FBR First Company",
            company_abbr="FFC",
            country="Pakistan",
            currency="PKR",
            timezone="Asia/Karachi",
            chart_of_accounts="Standard",
            fy_start_date=f"{year}-01-01",
            fy_end_date=f"{year}-12-31",
            language="English",
        )
    )
    # Before the first test starts.
    frappe.db.commit()  # nosemgrep


def have_last_year():
    """Some tests are about the months before this one. A new site only has the year that it is now."""
    year = add_months(getdate(), -12).year
    if not get_fiscal_year(f"{year}-12-31", raise_on_missing=False):
        frappe.get_doc(
            doctype="Fiscal Year",
            year=f"_FBR {year}",
            year_start_date=f"{year}-01-01",
            year_end_date=f"{year}-12-31",
        ).insert()


def fbr_answer(status="Valid", number="7654321DI1", http_status=200, body=None):
    """What `requests.post` returns when FBR answers. The time counts: an invoice can be corrected for 72
    hours."""
    if body is None:
        body = {
            "invoiceNumber": number if status == "Valid" else "",
            "dated": f"{now_datetime():%Y-%m-%d %H:%M:%S}",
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
        create_fixed_lists()
        have_last_year()
        # Its tax accounts and templates come with it.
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
        cls.customer = cls._party("Customer", f"_FBR Buyer {suffix}", tax_id="7654321")
        cls._address("Customer", cls.customer)
        cls._address("Company", cls.company.name)

        cls.item = cls._item(f"_FBR Item {suffix}", STANDARD)

    @classmethod
    def _party(cls, doctype, name, **values):
        values = {
            "doctype": doctype,
            **(
                {"customer_name": name, "customer_type": "Company", "custom_province": "SINDH"}
                if doctype == "Customer"
                else {"supplier_name": name, "supplier_type": "Company", "country": "Pakistan"}
            ),
            **values,
        }
        return frappe.get_doc(values).insert().name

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
        values = {
            "doctype": "Item",
            "item_code": name,
            "item_group": frappe.db.get_value("Item Group", {"is_group": 0}),
            "stock_uom": "Nos",
            "is_stock_item": 0,
            "custom_hs_code": "0101.2100",
            "custom_sale_type": sale_type,
            **values,
        }
        code = values["custom_hs_code"]
        if code and not frappe.db.exists("HS Code", code):
            frappe.get_doc(doctype="HS Code", code_number=code).insert()
        return frappe.get_doc(values).insert().name

    def setUp(self):
        super().setUp()
        # Version 16 rolls back only after the whole class, later versions after each test.
        frappe.db.savepoint("before_fbr_test")
        self.addCleanup(self._undo_test)
        # Only in tests.
        frappe.set_user("Administrator")  # nosemgrep
        # Whatever else is on this site stays out of it.
        frappe.db.set_value("Company", {"name": ["!=", self.company.name]}, "custom_fbr_enabled", 0)
        for doctype in ("FBR Queue", "FBR Incident"):
            frappe.db.delete(doctype)
        frappe.cache.delete_keys("fbr_")
        # No live lookups unless a test asks for them.
        patcher = patch(
            "fbr_e_invoicing.api.build_fbr_payload.get_live_registration_type",
            return_value=None,
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        # Nothing leaves this server. A test that needs an answer from FBR makes one up.
        for method in ("get", "post"):
            patcher = patch(f"requests.{method}", side_effect=requests.Timeout)
            patcher.start()
            self.addCleanup(patcher.stop)
        # Jobs are run by hand through `process`.
        patcher = patch("fbr_e_invoicing.api.fbr_queue._enqueue_worker")
        patcher.start()
        self.addCleanup(patcher.stop)
        self._keep_to_one_transaction()

    def _keep_to_one_transaction(self):
        """The worker commits and rolls back. In a test that only goes back to its last commit."""
        rollback = frappe.db.rollback
        frappe.db.savepoint("fbr_commit")
        for name, replacement in (
            ("commit", lambda **kwargs: frappe.db.savepoint("fbr_commit")),
            (
                "rollback",
                lambda *, save_point=None, **kwargs: rollback(save_point=save_point or "fbr_commit"),
            ),
        ):
            patcher = patch.object(frappe.db, name, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _undo_test(self):
        frappe.db.rollback(save_point="before_fbr_test")
        frappe.clear_document_cache("Company", self.company.name)

    def set_company(self, **values):
        frappe.db.set_value("Company", self.company.name, values)
        frappe.clear_document_cache("Company", self.company.name)

    def go_live(self):
        """From here on the Company of this test reports real invoices."""
        company = frappe.get_doc("Company", self.company.name)
        company.update({"custom_fbr_mode": "Production", "custom_fbr_production_token": "live-token"})
        company.save()

    def set_default_print_format(self, doctype, print_format):
        frappe.make_property_setter(
            {
                "doctype_or_field": "DocType",
                "doctype": doctype,
                "property": "default_print_format",
                "value": print_format,
            }
        )
        self.addCleanup(frappe.clear_cache, doctype=doctype)

    def account(self, name):
        return frappe.db.get_value("Account", {"company": self.company.name, "account_name": name})

    def template(self, title="FBR Standard GST 18%"):
        return frappe.db.get_value("Item Tax Template", {"company": self.company.name, "title": title})

    def invoice(self, items=None, taxes=(("GST 18%", 18),), submit=False, **values):
        doc = frappe.get_doc(
            {
                "doctype": "Sales Invoice",
                "company": self.company.name,
                "customer": self.customer,
                "currency": "PKR",
                "posting_date": nowdate(),
                "due_date": nowdate(),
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

    def purchase(self, supplier, rate=1000, taxes=(("GST 18%", 18),), submit=True, **values):
        """A Purchase Invoice for one item."""
        doc = frappe.get_doc(
            {
                "doctype": "Purchase Invoice",
                "company": self.company.name,
                "supplier": supplier,
                "currency": "PKR",
                "posting_date": nowdate(),
                "bill_no": random_string(6),
                "bill_date": values.get("posting_date") or nowdate(),
                "set_posting_time": 1,
                "items": [{"item_code": self.item, "qty": 1, "rate": rate}],
                "taxes": [
                    {
                        "category": "Total",
                        "add_deduct_tax": "Add",
                        "charge_type": "On Net Total",
                        "account_head": self.account(name),
                        "description": name,
                        "rate": rate,
                    }
                    for name, rate in taxes
                ],
                **values,
            }
        ).insert()
        return doc.submit() if submit else doc

    def fbr_number(self, seller="1234567", date=None, extra=0):
        """An FBR Invoice Number as FBR gives them out: who sold, and when."""
        time = get_datetime(date or now_datetime()).replace(tzinfo=ZoneInfo(get_system_timezone()))
        return f"{seller}DI{int(time.timestamp() * 1000) + extra}"

    def user(self, *roles):
        """A new user. As on a real site, the name is random from version 17 on."""
        doc = frappe.get_doc(
            doctype="User",
            email=f"fbr-{random_string(5)}@example.com",
            first_name="FBR",
            send_welcome_email=0,
            roles=[{"role": role} for role in roles],
        )
        doc.flags.random_id = True
        return doc.insert().name

    def queue_item(self, doc):
        name = frappe.db.get_value("FBR Queue", {"document_name": doc.name})
        return frappe.get_doc("FBR Queue", name) if name else None

    def process(self, doc, answer, confirmed=False):
        """Queue `doc` and send it. `answer` is what FBR says, or how the connection fails."""
        result = fbr_queue.post_invoice_to_fbr(doc.doctype, doc.name, confirmed=confirmed)
        self.assertEqual(result, {"state": "queued"})
        return self.send(doc, answer)

    def send(self, doc, answer):
        """Send `doc`, which is in the queue already."""
        name = self.queue_item(doc).name
        frappe.db.set_value("FBR Queue", name, "status", "Processing")
        # Replaced in _keep_to_one_transaction.
        frappe.db.commit()  # nosemgrep
        with self.fbr_says(answer) as post:
            fbr_queue.process_item(name)
        doc.reload()
        return post

    def fbr_says(self, *answers):
        """FBR's answers one after the other, or the same one every time."""
        options = {"return_value": answers[0]}
        if len(answers) > 1 or isinstance(answers[0], Exception):
            options = {"side_effect": answers if len(answers) > 1 else answers[0]}
        return patch("fbr_e_invoicing.api.fbr_client.requests.post", **options)


class LiveTestCase(FBRTestCase):
    """A Company in Production mode. Emails are caught, FBR's answers are made up."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company.update({"custom_fbr_mode": "Production", "custom_fbr_production_token": "live-token"})
        cls.company.save()

    def setUp(self):
        super().setUp()
        self.set_company(
            custom_fbr_alert_emails="staff@example.com",
            custom_fbr_report_after=30,
            custom_fbr_failure_reports="Manual",
            custom_fbr_board_email="",
            custom_fbr_commissioner_email="",
        )
        patcher = patch("frappe.sendmail")
        self.sendmail = patcher.start()
        self.addCleanup(patcher.stop)
