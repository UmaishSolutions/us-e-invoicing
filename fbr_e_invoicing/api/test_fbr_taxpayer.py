from unittest.mock import patch

import frappe
import requests
from frappe.utils import add_days, getdate, nowdate

from fbr_e_invoicing.api import fbr_taxpayer
from fbr_e_invoicing.api.fbr_taxpayer import (
    ACTIVE,
    CHECKED_FIELD,
    CNIC,
    FILER,
    FILER_DATE_FIELD,
    FILER_FIELD,
    INACTIVE,
    LIKELY_NON_FILER,
    NON_FILER,
    NOT_REGISTERED,
    NTN,
    REGISTRATION_FIELD,
    STATUS_FIELD,
    STN,
    get_advice,
    get_filer_status,
    get_numbers,
    get_sales_tax_status,
)
from fbr_e_invoicing.api.fbr_test_case import FBRTestCase, LiveTestCase
from fbr_e_invoicing.fbr_e_invoicing.report.fbr_taxpayer_status.fbr_taxpayer_status import execute
from fbr_e_invoicing.utils import SETTINGS

SELLER, PERSON, STRN = "2345678", "3520212345671", "0300234567801"


class TaxpayerTestCase:
    """FBR's answers, made up."""

    def fbr_knows(self, answers):
        """{number: (on the Active Taxpayers List, registered)}. Returns the list of what was asked."""
        asked = []

        def answer(number, position):
            asked.append(number)
            found = answers.get(number, (None, None))
            if isinstance(found, Exception):
                raise found
            return found[position]

        for position, name in enumerate(("get_active_taxpayer_status", "get_live_registration_type")):
            patcher = patch(
                f"fbr_e_invoicing.api.fbr_taxpayer.{name}",
                side_effect=lambda number, company, position=position, **_options: answer(number, position),
            )
            patcher.start()
            self.addCleanup(patcher.stop)
        return asked

    def get(self, doctype, name, *fields):
        return frappe.db.get_value(doctype, name, fields)

    def only(self, *names):
        """Nobody else is of interest."""
        for doctype in ("Customer", "Supplier"):
            frappe.db.set_value(doctype, {"name": ["not in", names]}, "disabled", 1)


class TestNumbers(TaxpayerTestCase, FBRTestCase):
    def test_which_numbers_can_be_asked_about(self):
        row = frappe._dict(tax_id="2345678-9", ntn="A234567", nic="35202-1234567-1", stn="0300-2345-67801")
        self.assertEqual(get_numbers("Customer", row), {SELLER: NTN, "A234567": NTN, PERSON: CNIC, STRN: STN})
        # A person's Tax ID is the CNIC. Twice the same number is asked about once.
        self.assertEqual(get_numbers("Supplier", {"tax_id": PERSON, "custom_cnic": PERSON}), {PERSON: CNIC})
        self.assertEqual(get_numbers("Customer", {"tax_id": "12", "nic": "123", "stn": "9"}), {})
        # The tax number of another country can look like an NTN.
        self.assertEqual(get_numbers("Supplier", {"tax_id": "123456789", "country": "China"}), {})

    def test_who_needs_a_number(self):
        for doctype, values, needs_one in (
            ("Customer", {"customer_type": "Company"}, True),
            ("Customer", {"customer_type": "Individual"}, False),
            ("Customer", {"customer_type": "Company", "default_currency": "USD"}, False),
            ("Supplier", {"supplier_type": "Individual", "country": "Pakistan"}, True),
            ("Supplier", {"supplier_type": "Company", "country": "China", "tax_id": "123"}, False),
        ):
            advice = " ".join(get_advice(doctype, values))
            self.assertEqual("Enter the NTN or CNIC" in advice, needs_one, values)
            self.assertEqual(bool(advice), needs_one, values)

    def test_cnic_on_the_form(self):
        customer = frappe.get_doc("Customer", self.customer)
        self.assertEqual(customer.meta.get_label("nic"), "CNIC")
        customer.nic = PERSON
        customer.save()
        self.assertEqual(customer.nic, "35202-1234567-1")
        frappe.clear_messages()
        customer.nic = "35202-123"
        customer.save()
        self.assertEqual(customer.nic, "35202-123")
        self.assertIn("13 digits", frappe.get_message_log()[0]["message"])
        # Said once, not every time.
        frappe.clear_messages()
        customer.save()
        self.assertEqual(frappe.get_message_log(), [])
        supplier = frappe.get_doc("Supplier", self._party("Supplier", "_FBR Person", custom_cnic=PERSON))
        self.assertEqual(supplier.custom_cnic, "35202-1234567-1")

    def test_what_to_do(self):
        supplier = {"tax_id": SELLER, STATUS_FIELD: INACTIVE, CHECKED_FIELD: nowdate()}
        for values, expected, unexpected in (
            ({FILER_FIELD: LIKELY_NON_FILER}, ["twice the rate", f"ATL {SELLER}", "sole proprietor"], []),
            # A person is asked about by the CNIC.
            ({FILER_FIELD: LIKELY_NON_FILER, "custom_cnic": PERSON}, [f"ATL {PERSON}"], ["sole proprietor"]),
            ({FILER_FIELD: NON_FILER, FILER_DATE_FIELD: nowdate()}, ["twice the rate"], ["9966"]),
            ({STATUS_FIELD: NOT_REGISTERED}, ["cannot be concluded", "9966"], ["twice the rate"]),
            ({STATUS_FIELD: None, CHECKED_FIELD: None}, [], ["9966", "input tax"]),
            ({STATUS_FIELD: ACTIVE, FILER_FIELD: FILER}, [], ["9966", "input tax", "twice the rate"]),
            # The answer by SMS counts more than what FBR says about sales tax, but not forever.
            ({STATUS_FIELD: ACTIVE, FILER_FIELD: NON_FILER, FILER_DATE_FIELD: nowdate()}, [], ["9966"]),
            ({FILER_FIELD: FILER, FILER_DATE_FIELD: add_days(nowdate(), -100)}, ["Ask FBR again"], []),
        ):
            advice = " ".join(get_advice("Supplier", {**supplier, **values}))
            for text in expected:
                self.assertIn(text, advice, values)
            for text in unexpected:
                self.assertNotIn(text, advice, values)
        # Whether customers file matters only to those who collect advance tax.
        customer = {"tax_id": SELLER, STATUS_FIELD: NOT_REGISTERED, CHECKED_FIELD: nowdate()}
        self.assertNotIn("9966", " ".join(get_advice("Customer", customer)))


class TestSalesTax(TaxpayerTestCase, LiveTestCase):
    def setUp(self):
        super().setUp()
        self.supplier = self._party("Supplier", "_FBR Supplier", tax_id=SELLER)

    def test_what_fbr_says(self):
        def answers(*rows):
            return [
                frappe._dict(kind=kind, sales_tax=on_list, registration=registered)
                for kind, on_list, registered in rows
            ]

        for rows, status in (
            ([(NTN, "Active", "Registered")], ACTIVE),
            ([(NTN, "Inactive", "Registered")], INACTIVE),
            ([(NTN, "Inactive", "Unregistered")], NOT_REGISTERED),
            ([(NTN, None, "Unregistered")], NOT_REGISTERED),
            ([(NTN, None, "Registered")], None),
            ([(NTN, None, None)], None),
            # FBR knows a sole proprietor by the CNIC.
            ([(NTN, "Inactive", "Unregistered"), (CNIC, "Active", "Registered")], ACTIVE),
            ([(NTN, "Inactive", "Unregistered"), (CNIC, "Inactive", "Registered")], INACTIVE),
            # As long as one answer is missing, nobody is accused of anything.
            ([(NTN, "Inactive", "Unregistered"), (CNIC, None, None)], None),
            # An STN can only confirm.
            ([(STN, "Active", "Registered")], ACTIVE),
            ([(STN, "Inactive", "Unregistered")], ""),
            ([(NTN, "Inactive", "Registered"), (STN, "Inactive", "Unregistered")], INACTIVE),
        ):
            self.assertEqual(get_sales_tax_status(answers(*rows)), status, rows)

        # Section 2(1A) of the Sales Tax Act: who is active has also filed the income tax return.
        for status, rows, filer in (
            (ACTIVE, [(NTN, "Active", "Registered")], FILER),
            (INACTIVE, [(NTN, "Inactive", "Registered")], LIKELY_NON_FILER),
            (
                INACTIVE,
                [(NTN, "Inactive", "Unregistered"), (CNIC, "Inactive", "Registered")],
                LIKELY_NON_FILER,
            ),
            # FBR has not said whether this one is registered at all.
            (INACTIVE, [(NTN, "Inactive", None)], ""),
            (NOT_REGISTERED, [(NTN, "Inactive", "Unregistered")], ""),
            ("", [(STN, "Inactive", "Unregistered")], ""),
        ):
            self.assertEqual(get_filer_status(status, answers(*rows)), filer, rows)

    def test_check_from_the_list(self):
        self.fbr_knows({SELLER: ("Inactive", "Registered")})
        other = self._party("Supplier", "_FBR No Number")
        answer = fbr_taxpayer.check_taxpayers("Supplier", [self.supplier, other])
        self.assertEqual(
            {row.name: (row.sales_tax or "", row.has_number) for row in answer["results"]},
            {self.supplier: (INACTIVE, True), other: ("", False)},
        )
        self.assertEqual((answer["queued"], answer["silent"], answer["has_token"]), (0, False, True))
        self.assertIn("input tax", answer["results"][0].advice[0])
        self.assertIn("Enter the NTN or CNIC", answer["results"][1].advice[0])
        status, checked_on = self.get("Supplier", self.supplier, STATUS_FIELD, CHECKED_FIELD)
        self.assertEqual(status, INACTIVE)
        self.assertTrue(checked_on)
        # Another number, another answer. The same one written differently is none.
        doc = frappe.get_doc("Supplier", self.supplier)
        doc.tax_id = f"{SELLER}-1"
        doc.save()
        self.assertEqual(doc.get(STATUS_FIELD), INACTIVE)
        doc.custom_stn = STRN
        doc.save()
        self.assertFalse(doc.get(STATUS_FIELD) or doc.get(CHECKED_FIELD))
        self.assertRaises(frappe.ValidationError, fbr_taxpayer.check_taxpayers, "User", ["Guest"])
        with self.set_user(self.user("Employee")):
            self.assertRaises(
                frappe.PermissionError, fbr_taxpayer.check_taxpayers, "Supplier", [self.supplier]
            )

    def test_every_number_of_one_customer(self):
        """FBR knows a sole proprietor by the CNIC, but invoices carry the NTN."""
        customer = frappe.get_doc("Customer", self.customer)
        customer.update({"tax_id": SELLER, "nic": PERSON, "stn": STRN, REGISTRATION_FIELD: "Registered"})
        customer.save()
        asked = self.fbr_knows(
            {
                SELLER: ("Inactive", "Unregistered"),
                PERSON: ("Active", "Registered"),
                STRN: ("Inactive", "Unregistered"),
            }
        )
        # As the browser sends it.
        [party] = fbr_taxpayer.check_taxpayers("Customer", frappe.as_json([self.customer]))["results"]
        self.assertEqual(asked, [SELLER, SELLER, PERSON, PERSON, STRN, STRN])
        self.assertEqual([answer.kind for answer in party.answers], [NTN, CNIC, STN])
        self.assertEqual(party.sales_tax, ACTIVE)
        self.assertIn(f"FBR knows the customer by CNIC {PERSON}", party.advice[0])
        # What FBR says about the number that invoices carry.
        self.assertEqual(self.get("Customer", self.customer, REGISTRATION_FIELD), "Unregistered")
        note = frappe.db.get_value(
            "Comment", {"reference_name": self.customer, "comment_type": "Info"}, "content"
        )
        self.assertIn("from Registered to Unregistered", note)

    def test_filer_status_follows_from_sales_tax(self):
        def check(*answer):
            self.fbr_knows({SELLER: answer})
            [party] = fbr_taxpayer.check_taxpayers("Supplier", [self.supplier])["results"]
            self.assertEqual(party.filer, self.get("Supplier", self.supplier, FILER_FIELD))
            return party.filer

        self.assertEqual(check("Active", "Registered"), FILER)
        self.assertEqual(check("Inactive", "Registered"), LIKELY_NON_FILER)
        # Whoever withholds tax may have to prove later what was known at the time.
        notes = {"reference_name": self.supplier, "comment_type": "Info"}
        self.assertIn(
            "from Filer to Likely Non-Filer",
            " ".join(frappe.get_all("Comment", filters=notes, pluck="content")),
        )
        # Without an answer, everything stays.
        self.assertEqual(check(None, None), LIKELY_NON_FILER)
        self.assertIsNone(check("Inactive", "Unregistered"))
        self.assertIn(
            "from Likely Non-Filer to Not Known",
            " ".join(frappe.get_all("Comment", filters=notes, pluck="content")),
        )

    def test_filer_status_by_hand(self):
        def save(**values):
            doc = frappe.get_doc("Supplier", self.supplier)
            doc.update(values)
            doc.save()
            return doc

        def check():
            fbr_taxpayer.check_taxpayers("Supplier", [self.supplier])
            return self.get("Supplier", self.supplier, FILER_FIELD, FILER_DATE_FIELD)

        self.fbr_knows({SELLER: ("Inactive", "Registered")})
        self.assertEqual(check(), (LIKELY_NON_FILER, None))
        # FBR's answer by SMS counts more.
        self.assertEqual(save(**{FILER_FIELD: FILER}).get(FILER_DATE_FIELD), getdate())
        self.assertEqual(check(), (FILER, getdate()))
        # Asked again, with the same answer.
        earlier = getdate(add_days(nowdate(), -5))
        save(**{FILER_DATE_FIELD: earlier})
        self.assertEqual(check(), (FILER, earlier))
        # Clearing the field, or only the date, hands it back to the app.
        doc = save(**{FILER_FIELD: ""})
        self.assertFalse(doc.get(FILER_DATE_FIELD) or doc.get(CHECKED_FIELD))
        self.assertEqual(check(), (LIKELY_NON_FILER, None))
        save(**{FILER_FIELD: FILER})
        self.assertFalse(save(**{FILER_DATE_FIELD: None}).get(CHECKED_FIELD))
        self.assertEqual(check(), (LIKELY_NON_FILER, None))
        # Another number is somebody else.
        save(**{FILER_FIELD: FILER})
        doc = save(custom_cnic=PERSON)
        self.assertFalse(doc.get(FILER_FIELD) or doc.get(FILER_DATE_FIELD))
        # The answer can be entered together with the number.
        doc = save(custom_cnic="", **{FILER_FIELD: NON_FILER})
        self.assertEqual((doc.get(FILER_FIELD), doc.get(FILER_DATE_FIELD)), (NON_FILER, getdate()))

    def test_form_that_is_saved_while_fbr_answers(self):
        def answer_after(**values):
            def answer(number, company, **_options):
                frappe.db.set_value("Supplier", self.supplier, values)
                return "Active"

            with patch("fbr_e_invoicing.api.fbr_taxpayer.get_active_taxpayer_status", side_effect=answer):
                fbr_taxpayer.check_new_numbers("Supplier", self.supplier)
            return self.get("Supplier", self.supplier, STATUS_FIELD, FILER_FIELD, FILER_DATE_FIELD)

        by_hand = {FILER_FIELD: NON_FILER, FILER_DATE_FIELD: nowdate()}
        self.assertEqual(answer_after(**by_hand), (ACTIVE, NON_FILER, getdate()))
        # The answer is about the number that the supplier had before.
        nothing = {STATUS_FIELD: None, FILER_FIELD: None, FILER_DATE_FIELD: None}
        self.assertEqual(answer_after(tax_id="8765432", **nothing), (None, None, None))

    def test_form_that_was_open_during_the_check(self):
        doc = frappe.get_doc("Supplier", self.supplier)
        self.fbr_knows({SELLER: ("Active", "Registered")})
        fbr_taxpayer.check_taxpayers("Supplier", [self.supplier])
        doc.supplier_details = "Called today"
        doc.save()
        self.assertEqual(
            self.get("Supplier", self.supplier, STATUS_FIELD, FILER_FIELD, FILER_DATE_FIELD),
            (ACTIVE, FILER, None),
        )
        self.assertTrue(self.get("Supplier", self.supplier, CHECKED_FIELD))

    def test_new_numbers_are_checked_after_saving(self):
        asked = self.fbr_knows({SELLER: ("Active", "Registered"), "7654321": ("Active", "Registered")})
        found = fbr_taxpayer.check_new_numbers("Supplier", self.supplier)
        self.assertEqual((found[STATUS_FIELD], found[FILER_FIELD]), (ACTIVE, FILER))
        self.assertTrue(found[CHECKED_FIELD])
        self.assertIn(REGISTRATION_FIELD, fbr_taxpayer.check_new_numbers("Customer", self.customer))
        self.assertEqual(asked, [SELLER, "7654321"])
        # Only if the app may ask by itself, and not with the numbers of a test.
        frappe.db.set_single_value(SETTINGS, "check_taxpayers", 0)
        self.assertIsNone(fbr_taxpayer.check_new_numbers("Supplier", self.supplier))
        frappe.db.set_single_value(SETTINGS, "check_taxpayers", 1)
        with patch("fbr_e_invoicing.api.fbr_taxpayer.is_live", return_value=False):
            self.assertIsNone(fbr_taxpayer.check_new_numbers("Supplier", self.supplier))
        self.assertEqual(len(asked), 2)
        self.fbr_knows({SELLER: requests.ConnectionError("no route")})
        self.assertEqual(fbr_taxpayer.check_new_numbers("Supplier", self.supplier)[FILER_FIELD], FILER)
        with self.set_user(self.user("Employee")):
            self.assertRaises(
                frappe.PermissionError, fbr_taxpayer.check_new_numbers, "Supplier", self.supplier
            )

    def test_without_a_token(self):
        asked = self.fbr_knows({})
        frappe.db.set_value("Supplier", self.supplier, {STATUS_FIELD: ACTIVE, FILER_FIELD: FILER})
        others = [self._party("Supplier", f"_FBR Supplier {number}", tax_id=SELLER) for number in range(4)]
        with patch("fbr_e_invoicing.api.fbr_taxpayer.get_company_to_ask", return_value=None):
            answer = fbr_taxpayer.check_taxpayers("Supplier", [self.supplier, *others])
        self.assertEqual((asked, answer["has_token"], answer["silent"]), ([], False, False))
        # What was known before stays.
        self.assertEqual([row.filer for row in answer["results"]], [FILER, *[None] * 4])

    def test_long_list_goes_on_in_the_background(self):
        self.fbr_knows({SELLER: ("Active", None)})
        names = [self._party("Supplier", f"_FBR Supplier {number}", tax_id=SELLER) for number in range(3)]
        with patch("frappe.enqueue") as enqueue, patch.object(fbr_taxpayer, "MAX_SECONDS", 1e-9):
            answer = fbr_taxpayer.check_taxpayers("Supplier", names)
        self.assertEqual((len(answer["results"]), answer["queued"]), (1, 2))
        self.assertEqual(enqueue.call_args.kwargs["names"], names[1:])

    def test_nightly_check(self):
        asked = self.fbr_knows({SELLER: ("Active", None), "7654321": ("Active", None)})
        self.only(self.customer, self.supplier)
        frappe.db.set_single_value(SETTINGS, "check_taxpayers", 0)
        fbr_taxpayer.check_due_taxpayers()
        self.assertEqual(asked, [])
        frappe.db.set_single_value(SETTINGS, "check_taxpayers", 1)
        # They can never be asked about, so they must not use up what can be asked in a day.
        for number in range(3):
            self._party("Customer", f"_FBR Buyer {number}", tax_id="12")
        with patch.object(fbr_taxpayer, "MAX_PER_DAY", 1):
            for _night in range(2):
                fbr_taxpayer.check_due_taxpayers()
                self.assertEqual(asked, ["7654321", SELLER])
        frappe.db.set_value("Customer", self.customer, CHECKED_FIELD, add_days(nowdate(), -8))
        fbr_taxpayer.check_due_taxpayers()
        self.assertEqual(asked, ["7654321", SELLER, "7654321"])
        self.assertEqual(self.get("Customer", self.customer, STATUS_FIELD), ACTIVE)

    def test_no_answer_from_fbr(self):
        # What was known before stays.
        frappe.db.set_value("Supplier", self.supplier, STATUS_FIELD, ACTIVE)
        numbers = [str(number) for number in range(3000001, 3000006)]
        names = [self._party("Supplier", f"_FBR Supplier {number}", tax_id=number) for number in numbers]
        self.fbr_knows({})
        results, silent = fbr_taxpayer.check_parties("Supplier", [self.supplier, *names], self.company.name)
        self.assertEqual((len(results), silent), (fbr_taxpayer.MAX_WITHOUT_ANSWER, True))
        self.assertFalse(any(result.answered for result in results))
        self.assertEqual(self.get("Supplier", self.supplier, STATUS_FIELD), ACTIVE)
        self.fbr_knows({SELLER: requests.ConnectionError("no route")})
        answer = fbr_taxpayer.check_taxpayers("Supplier", [self.supplier, *names])
        self.assertEqual((answer["results"], answer["silent"], answer["queued"]), ([], True, 0))

    def test_report(self):
        bad, new = (
            self._party("Supplier", f"_FBR {name}", tax_id=number)
            for name, number in (("Bad Supplier", "8765432"), ("New Supplier", "8765433"))
        )
        self.only(self.customer, self.supplier, bad, new)
        self.fbr_knows({SELLER: ("Active", "Registered"), "8765432": ("Inactive", "Registered")})
        fbr_taxpayer.check_taxpayers("Supplier", [self.supplier, bad])
        columns, rows, _message, _chart, summary = execute({"party_type": "Supplier"})
        self.assertEqual(
            {row.party: row.filer for row in rows}, {self.supplier: FILER, bad: LIKELY_NON_FILER, new: None}
        )
        self.assertEqual([entry["value"] for entry in summary], [3, 1, 1, 1])
        self.assertTrue({column["fieldname"] for column in columns} <= set(rows[0]))
        [row] = execute({"party_type": "Supplier", "only_to_check": 1})[1]
        self.assertEqual(row.party, bad)
        for text in ("input tax", "twice the rate", "sole proprietor", "9966"):
            self.assertIn(text, row.what_to_do)
        columns, rows, *_rest = execute()
        self.assertEqual([row.party for row in rows], [self.customer])
        self.assertIn("registration", [column["fieldname"] for column in columns])
        self.assertRaises(frappe.ValidationError, execute, {"party_type": "User"})
        with self.set_user(self.user("Employee")):
            self.assertRaises(frappe.PermissionError, execute)
