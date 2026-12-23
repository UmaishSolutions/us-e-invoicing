from unittest.mock import patch

import frappe
from frappe.utils import add_days, add_months, nowdate

from fbr_e_invoicing.api import fbr_taxpayer
from fbr_e_invoicing.api.fbr_purchase import (
    MATCH_FIELD,
    MATCHES,
    NOT_IN_LIST,
    NUMBER_FIELD,
    get_number_problems,
    get_purchases,
    get_seller,
    read_invoice_number,
)
from fbr_e_invoicing.api.fbr_taxpayer import ACTIVE, CHECKED_FIELD, INACTIVE, NOT_REGISTERED, STATUS_FIELD
from fbr_e_invoicing.api.fbr_test_case import FBRTestCase, LiveTestCase
from fbr_e_invoicing.fbr_e_invoicing.report.fbr_input_tax_report.fbr_input_tax_report import execute
from fbr_e_invoicing.utils import SETTINGS

SELLER = "2345678"


class TestPurchases(FBRTestCase):
    def setUp(self):
        super().setUp()
        self.supplier = self._party("Supplier", "_FBR Supplier", tax_id=f"{SELLER}-9")

    def get_row(self, doc):
        rows = get_purchases(self.company.name, add_months(nowdate(), -1), nowdate())
        return next(row for row in rows if row.name == doc.name)

    def new_account(self, name, root_type, **values):
        parent = {"company": self.company.name, "root_type": root_type, "is_group": 1}
        return (
            frappe.get_doc(
                doctype="Account",
                company=self.company.name,
                account_name=name,
                parent_account=frappe.db.get_value("Account", parent),
                **values,
            )
            .insert()
            .name
        )

    def get_problems(self, doc):
        return " ".join(self.get_row(doc).problems)

    def messages(self, doc):
        frappe.clear_messages()
        doc.save()
        return " ".join(message["message"] for message in frappe.get_message_log())

    def test_number_that_was_scanned(self):
        number = self.fbr_number(SELLER)
        for text in (number, f" {number.lower()} ", f"https://e.fbr.gov.pk/?inv={number}&x=1"):
            self.assertEqual(read_invoice_number(text), number)
        self.assertEqual(read_invoice_number(None), "")
        # As FBR's older POS system writes them.
        self.assertEqual(read_invoice_number("123456ABCD1234567890"), "123456ABCD1234567890")
        self.assertEqual(get_seller(number), SELLER)
        self.assertEqual(get_seller(self.fbr_number("3520112345671")), "3520112345671")
        self.assertEqual(get_seller("123456ABCD1234567890"), "")

    def test_number_of_somebody_else(self):
        number = self.fbr_number(SELLER)
        self.assertEqual(get_number_problems(number, f"{SELLER}-9", "1234567-8"), [])
        # A person can be registered with a CNIC and be known here by an NTN.
        self.assertEqual(get_number_problems(self.fbr_number("3520112345671"), SELLER, "1234567-8"), [])
        self.assertIn(SELLER, get_number_problems(number, "8765432", "1234567-8")[0])
        self.assertIn("own Company", get_number_problems(number, None, SELLER)[0])
        self.assertIn("PINV-1", get_number_problems(number, None, None, ["PINV-1"])[0])

    def test_hints_never_stop_a_purchase(self):
        doc = self.purchase(self.supplier, submit=False)
        doc.set(NUMBER_FIELD, f"https://e.fbr.gov.pk/?inv={self.fbr_number('8765432')}")
        self.assertIn("8765432", self.messages(doc))
        self.assertEqual(doc.get(NUMBER_FIELD)[:9], "8765432DI")
        # Only once.
        self.assertNotIn("8765432", self.messages(doc))
        doc.set(NUMBER_FIELD, self.fbr_number(SELLER))
        self.assertEqual(self.messages(doc), "")
        doc.submit()
        other = self.purchase(self.supplier, submit=False)
        other.set(NUMBER_FIELD, doc.get(NUMBER_FIELD))
        self.assertIn(doc.name, self.messages(other))

    def test_number_can_be_added_after_submitting(self):
        doc = self.purchase(self.supplier)
        self.assertIn("FBR Invoice Number is missing", self.get_problems(doc))
        doc.db_set(MATCH_FIELD, NOT_IN_LIST)
        doc.reload()
        doc.set(NUMBER_FIELD, self.fbr_number(SELLER).lower())
        doc.save()
        self.assertEqual(doc.get(NUMBER_FIELD), self.fbr_number(SELLER)[:9] + doc.get(NUMBER_FIELD)[9:])
        # The last comparison was about another number.
        self.assertFalse(frappe.db.get_value(doc.doctype, doc.name, MATCH_FIELD))
        self.assertEqual(self.get_row(doc).problems, [])

    def test_what_kind_of_tax_it_is(self):
        doc = self.purchase(self.supplier, taxes=(("GST 18%", 18), ("Further Tax 4%", 4)))
        row = self.get_row(doc)
        self.assertEqual((row.sales_tax, row.further_tax, row.input_tax), (180, 40, 180))
        # What is kept back from the supplier is no input tax.
        withheld = self.new_account("Sales Tax at Source", "Liability", account_type="Tax")
        doc = self.purchase(self.supplier, submit=False)
        doc.append(
            "taxes",
            {
                "category": "Total",
                "add_deduct_tax": "Deduct",
                "charge_type": "Actual",
                "account_head": withheld,
                "description": "Withheld",
                "tax_amount": 36,
            },
        )
        doc.submit()
        self.assertEqual(self.get_row(doc).sales_tax, 180)
        # Booked as a cost: nobody claims it.
        self.new_account("Sales Tax not Claimed", "Expense")
        row = self.get_row(self.purchase(self.supplier, taxes=(("Sales Tax not Claimed", 18),)))
        self.assertEqual((row.input_tax, row.problems), (0, []))

    def test_what_keeps_fbr_from_accepting_the_tax(self):
        number = self.fbr_number(SELLER)
        doc = self.purchase(self.supplier, **{NUMBER_FIELD: number})
        self.assertEqual(self.get_row(doc).problems, [])
        for status, text in (
            (INACTIVE, "Active Taxpayers List"),
            (NOT_REGISTERED, "not registered"),
            (ACTIVE, ""),
        ):
            frappe.db.set_value("Supplier", self.supplier, STATUS_FIELD, status)
            self.assertIn(text, self.get_problems(doc))
        for result, text in (
            (NOT_IN_LIST, "does not have"),
            ("Cancelled at FBR", "cancelled"),
            ("Amount Differs", "another amount"),
        ):
            doc.db_set(MATCH_FIELD, result)
            self.assertIn(text, self.get_problems(doc))
        doc.db_set(MATCH_FIELD, MATCHES)
        self.assertEqual(self.get_row(doc).problems, [])
        frappe.db.set_value(doc.doctype, doc.name, {"bill_no": "", "bill_date": add_months(nowdate(), -7)})
        problems = self.get_problems(doc)
        self.assertIn("Supplier Invoice No", problems)
        self.assertIn("older than 6 tax periods", problems)
        frappe.db.set_value("Supplier", self.supplier, "tax_id", "123")
        self.assertIn("not an NTN or CNIC", self.get_problems(doc))
        # Imports come with a goods declaration.
        frappe.db.set_value("Supplier", self.supplier, {"tax_id": "", "country": "China"})
        self.assertEqual(self.get_problems(doc).count("Supplier"), 0)

    def test_large_purchases_are_paid_through_a_bank(self):
        cash = self.account("Cash")
        number = {NUMBER_FIELD: self.fbr_number(SELLER)}
        doc = self.purchase(
            self.supplier, rate=30000, is_paid=1, cash_bank_account=cash, paid_amount=35400, **number
        )
        self.assertEqual(self.get_row(doc).problems, [])
        # Everything from one supplier in the same month counts.
        late = self.purchase(self.supplier, rate=30000, **{NUMBER_FIELD: self.fbr_number(SELLER, extra=1)})
        self.assertIn("above Rs 50,000", self.get_problems(doc))
        self.assertEqual(self.get_row(late).problems, [])
        late.db_set("bill_date", add_days(nowdate(), -181))
        self.assertIn("within 180 days", self.get_problems(late))

    def test_report(self):
        good = self.purchase(self.supplier, **{NUMBER_FIELD: self.fbr_number(SELLER)})
        bad = self.purchase(self.supplier, rate=500)
        filters = {"company": self.company.name, "from_date": nowdate(), "to_date": nowdate()}
        columns, rows, *_rest, summary = execute(filters)
        self.assertEqual({row.name for row in rows}, {good.name, bad.name})
        self.assertEqual([entry["value"] for entry in summary], [270, 90, 1])
        self.assertTrue({"what_to_check", "input_tax"} & {column["fieldname"] for column in columns})
        rows = execute({**filters, "only_to_check": 1})[1]
        self.assertEqual([row.name for row in rows], [bad.name])
        self.assertIn("missing", rows[0].what_to_check)
        self.assertEqual(execute({"company": self.company.name})[1], [])
        with self.set_user(self.user("Employee")):
            self.assertRaises(frappe.PermissionError, execute, filters)


class TestTaxpayers(LiveTestCase):
    def setUp(self):
        super().setUp()
        self.supplier = self._party("Supplier", "_FBR Supplier", tax_id=SELLER)

    def fbr_knows(self, on_list=None, registered=None):
        for name, value in (
            ("get_active_taxpayer_status", on_list),
            ("get_live_registration_type", registered),
        ):
            options = {"side_effect": value} if callable(value) else {"return_value": value}
            patcher = patch(f"fbr_e_invoicing.api.fbr_taxpayer.{name}", **options)
            patcher.start()
            self.addCleanup(patcher.stop)

    def get_status(self, doctype, name):
        return frappe.db.get_value(doctype, name, STATUS_FIELD)

    def test_what_fbr_says(self):
        for on_list, registered, status in (
            ("Active", None, ACTIVE),
            ("In-Active", "Registered", INACTIVE),
            ("In-Active", "Unregistered", NOT_REGISTERED),
            (None, "Unregistered", NOT_REGISTERED),
            (None, "Registered", None),
            (None, None, None),
        ):
            self.fbr_knows(on_list, registered)
            self.assertEqual(fbr_taxpayer.ask_fbr(SELLER, self.company.name), status)

    def test_check_from_the_list(self):
        self.fbr_knows("In-Active", "Registered")
        other = self._party("Supplier", "_FBR No Number")
        result = fbr_taxpayer.check_taxpayers("Supplier", [self.supplier, other])
        self.assertEqual(result, {"statuses": {self.supplier: INACTIVE, other: ""}})
        self.assertEqual(self.get_status("Supplier", self.supplier), INACTIVE)
        self.assertTrue(frappe.db.get_value("Supplier", self.supplier, CHECKED_FIELD))
        # Another number, another answer. The same one written differently is none.
        doc = frappe.get_doc("Supplier", self.supplier)
        doc.tax_id = f"{SELLER}-1"
        doc.save()
        self.assertEqual(doc.get(STATUS_FIELD), INACTIVE)
        doc.tax_id = "8765432"
        doc.save()
        self.assertFalse(doc.get(STATUS_FIELD) or doc.get(CHECKED_FIELD))

        with patch("frappe.enqueue") as enqueue, patch.object(fbr_taxpayer, "MAX_AT_ONCE", 1):
            self.assertEqual(fbr_taxpayer.check_taxpayers("Supplier", [self.supplier, other]), {"queued": 2})
        self.assertTrue(enqueue.called)
        self.assertRaises(frappe.ValidationError, fbr_taxpayer.check_taxpayers, "User", ["Guest"])
        with self.set_user(self.user("Employee")):
            self.assertRaises(
                frappe.PermissionError, fbr_taxpayer.check_taxpayers, "Supplier", [self.supplier]
            )

    def test_nightly_check(self):
        asked = []

        def answer(tax_id, company):
            asked.append(tax_id)
            return "Active"

        self.fbr_knows(answer)
        frappe.db.set_value("Customer", {"name": ["!=", self.customer]}, "disabled", 1)
        frappe.db.set_value("Supplier", {"name": ["!=", self.supplier]}, "disabled", 1)
        frappe.db.set_single_value(SETTINGS, "check_taxpayers", 0)
        fbr_taxpayer.check_due_taxpayers()
        self.assertEqual(asked, [])
        frappe.db.set_single_value(SETTINGS, "check_taxpayers", 1)
        for _night in range(2):
            fbr_taxpayer.check_due_taxpayers()
            self.assertEqual(asked, ["7654321", SELLER])
        frappe.db.set_value("Customer", self.customer, CHECKED_FIELD, add_days(nowdate(), -8))
        fbr_taxpayer.check_due_taxpayers()
        self.assertEqual(asked, ["7654321", SELLER, "7654321"])
        self.assertEqual(self.get_status("Customer", self.customer), ACTIVE)

    def test_numbers_that_cannot_be_checked(self):
        """They come first every night, so they must not use up what can be asked in a day."""
        asked = []
        self.fbr_knows(lambda tax_id, company: asked.append(tax_id) or "Active")
        for doctype, name in (("Customer", self.customer), ("Supplier", self.supplier)):
            frappe.db.set_value(doctype, {"name": ["!=", name]}, "disabled", 1)
        frappe.db.set_single_value(SETTINGS, "check_taxpayers", 1)
        for number in range(3):
            self._party("Customer", f"_FBR Buyer {number}", tax_id="12")
        with patch.object(fbr_taxpayer, "MAX_PER_DAY", 1):
            fbr_taxpayer.check_due_taxpayers()
        self.assertEqual(asked, ["7654321", SELLER])

    def test_no_answer_from_fbr(self):
        self.fbr_knows()
        names = [
            self._party("Supplier", f"_FBR Supplier {number}", tax_id=str(number))
            for number in range(3000001, 3000006)
        ]
        statuses = fbr_taxpayer.check_parties("Supplier", names, self.company.name)
        self.assertEqual(list(statuses.values()), [None] * fbr_taxpayer.MAX_WITHOUT_ANSWER)
        # What was known before stays.
        frappe.db.set_value("Supplier", self.supplier, STATUS_FIELD, ACTIVE)
        fbr_taxpayer.check_party("Supplier", self.supplier, self.company.name)
        self.assertEqual(self.get_status("Supplier", self.supplier), ACTIVE)
