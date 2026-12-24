import csv
import io

import frappe
from erpnext.controllers.sales_and_purchase_return import make_return_doc
from frappe.utils import add_days, add_months, get_first_day, get_last_day, getdate, now_datetime, nowdate
from frappe.utils.xlsxutils import make_xlsx

from fbr_e_invoicing.api import fbr_list
from fbr_e_invoicing.api.fbr_client import UNCONFIRMED
from fbr_e_invoicing.api.fbr_comparison import (
    NOT_REPORTED,
    ONLY_AT_FBR,
    ONLY_HERE,
    OTHER_AMOUNT,
    STATUS_DIFFERS,
)
from fbr_e_invoicing.api.fbr_correction import record_fbr_correction
from fbr_e_invoicing.api.fbr_dashboard import get_dashboard
from fbr_e_invoicing.api.fbr_purchase import MATCH_FIELD, MATCHES, NOT_IN_LIST, NUMBER_FIELD
from fbr_e_invoicing.api.fbr_test_case import FBRTestCase, LiveTestCase, fbr_answer

# As in the Invoice Dashboard of FBR's portal.
HEADINGS = ["FBR Invoice No.", "Source Invoice No.", "Invoice Type", "Buyer", "Amount PKR", "Status"]
SELLER = "2345678"


def make_csv(rows, delimiter=","):
    text = io.StringIO()
    csv.writer(text, delimiter=delimiter).writerows(rows)
    return text.getvalue().encode()


class TestList(FBRTestCase):
    def setUp(self):
        super().setUp()
        self.first, self.second = self.fbr_number(), self.fbr_number(extra=1)
        self.rows = [
            HEADINGS,
            [self.first, "A-1", "Sale Invoice", "Buyer One", "1,180.00", "Valid"],
            [self.second, "A-2", "Sale Invoice", "Buyer Two", "Rs. 236", "Partially Edited & Cancelled"],
        ]

    def check(self, content):
        listed = fbr_list.read_list(content)
        self.assertEqual((listed.amount_column, listed.status_column), ("Amount PKR", "Status"))
        self.assertEqual(listed.columns, HEADINGS)
        first, second = listed.invoices[self.first], listed.invoices[self.second]
        self.assertEqual((first.amounts, first.status, first.party), ([1180], "Valid", "Buyer One"))
        self.assertEqual((second.amounts, second.status), ([236], "Edited"))
        self.assertEqual(getdate(first.date), getdate(nowdate()))

    def test_every_kind_of_file(self):
        title = [["Digital Invoicing"], []]
        self.check(make_csv(title + self.rows))
        self.check(make_csv(self.rows, ";"))
        self.check("\ufeff".encode() + make_csv(self.rows))
        self.check(make_csv(self.rows, "\t").decode().encode("utf-16"))
        self.check(make_xlsx(title + self.rows, "Invoices").getvalue())
        # Portals like to call a web page an Excel file.
        cells = "".join(f"<tr>{''.join(f'<td>{c}</td>' for c in row)}</tr>" for row in self.rows)
        self.check(f"<html><table>{cells}</table></html>".encode())

    def test_other_columns(self):
        rows = [
            [
                "Sr",
                "Invoice Ref",
                "Value of Sales",
                "Sales Tax",
                "Total Value incl. Sales Tax",
                "Seller Name",
            ],
            [1, self.first, 100, 18, 118, "Seller"],
            [2, self.first, 200, 36, 236, "Seller"],
        ]
        listed = fbr_list.read_list(make_csv(rows))
        self.assertEqual((listed.amount_column, listed.status_column), (rows[0][4], ""))
        self.assertEqual(listed.invoices[self.first].amounts, [118, 236])
        self.assertEqual(listed.invoices[self.first].party, "")
        listed = fbr_list.read_list(make_csv(rows), party_headings=fbr_list.SELLER_HEADINGS)
        self.assertEqual(listed.invoices[self.first].party, "Seller")
        self.assertEqual(fbr_list.read_list(make_csv(rows), "Value of Sales").amount_column, "Value of Sales")
        # Without headings only the numbers can be read.
        listed = fbr_list.read_list(make_csv(rows[1:]))
        self.assertEqual((listed.columns, listed.invoices[self.first].amounts), ([], []))

    def test_file_without_invoices(self):
        for content in (b"", b"a,b\n1,2", make_xlsx([["Name"], ["x"]], "x").getvalue()):
            self.assertRaisesRegex(
                frappe.ValidationError, "no FBR Invoice Number", fbr_list.read_list, content
            )

    def test_values(self):
        for value, amount in (
            ("1,180.50", 1180.5),
            ("PKR 5", 5),
            ("(1,000)", -1000),
            (7, 7),
            ("", None),
            (None, None),
            ("n/a", None),
        ):
            self.assertEqual(fbr_list.read_amount(value), amount)
        for value, status in (("CANCELLED", "Cancelled"), ("Partially Cancelled", "Edited"), (None, "Valid")):
            self.assertEqual(fbr_list.read_status(value), status)


class ComparisonTestCase(LiveTestCase):
    def compare(self, *rows, kind="Sales", **values):
        """`rows`: (number, amount, status) as FBR lists them."""
        data = [[number, "", "Sale Invoice", "Somebody", amount, status] for number, amount, status in rows]
        file = frappe.get_doc(
            doctype="File", file_name="list.csv", content=make_csv([HEADINGS, *data]), is_private=1
        ).insert()
        return frappe.get_doc(
            {
                "doctype": "FBR Comparison",
                "company": self.company.name,
                "compare": kind,
                "from_date": nowdate(),
                "to_date": nowdate(),
                "file": file.file_url,
                **values,
            }
        ).insert()

    def get_kinds(self, doc):
        return [(row.kind, row.number, row.document_name) for row in doc.differences]


class TestSales(ComparisonTestCase):
    def reported(self, extra=0, **values):
        doc = self.invoice(submit=True, **values)
        self.process(doc, fbr_answer(number=self.fbr_number(extra=extra)))
        return doc

    def test_nothing_to_do(self):
        docs = [self.reported(extra) for extra in range(2)]
        # With or without the taxes.
        doc = self.compare(
            (docs[0].custom_fbr_invoice_number, 236, "Valid"),
            (docs[1].custom_fbr_invoice_number, 200, "Valid"),
            # Cancelled ones count for nobody.
            (self.fbr_number(extra=9), 500, "Cancelled"),
        )
        self.assertEqual((doc.result, doc.difference_count, doc.match_count), ("Balanced", 0, 3))
        self.assertEqual((doc.listed_count, doc.invoice_count), (2, 2))
        # The same kind of amount on both sides.
        self.assertEqual((doc.listed_amount, doc.invoice_amount), (436, 436))

    def test_differences(self):
        docs = [self.reported(extra) for extra in range(4)]
        numbers = [doc.custom_fbr_invoice_number for doc in docs]
        unknown = self.fbr_number(extra=9)
        doc = self.compare(
            (numbers[0], 236, "Cancelled"),
            (numbers[1], 999, "Valid"),
            (numbers[2], 236, "Partially Edited"),
            (unknown, 777, "Valid"),
        )
        self.assertEqual(
            self.get_kinds(doc),
            [
                (ONLY_AT_FBR, unknown, None),
                (ONLY_HERE, numbers[3], docs[3].name),
                (STATUS_DIFFERS, numbers[0], docs[0].name),
                (STATUS_DIFFERS, numbers[2], docs[2].name),
                (OTHER_AMOUNT, numbers[1], docs[1].name),
            ],
        )
        self.assertEqual((doc.result, doc.difference_count, doc.match_count), ("Needs Attention", 5, 0))
        self.assertIn("999.00", doc.differences[4].what_to_do)
        self.assertIn("236.00", doc.differences[4].what_to_do)

    def test_corrected_invoices(self):
        kept, edited = self.reported(1), self.reported(2)
        record_fbr_correction(kept.doctype, kept.name, "Cancelled", str(now_datetime()), "Wrong buyer")
        doc = self.compare(
            (kept.custom_fbr_invoice_number, 236, "Valid"), (edited.custom_fbr_invoice_number, 236, "Edited")
        )
        self.assertIn("still has it", doc.differences[0].what_to_do)
        record_fbr_correction(edited.doctype, edited.name, "Edited", str(now_datetime()), "Wrong amount")
        edited.reload()
        edited.cancel()
        amended = frappe.copy_doc(edited, ignore_no_copy=True)
        amended.update({"amended_from": edited.name, "docstatus": 0})
        amended.insert().submit()
        self.assertEqual(amended.custom_fbr_invoice_number, edited.custom_fbr_invoice_number)
        doc = self.compare(
            (kept.custom_fbr_invoice_number, 236, "Cancelled"),
            (edited.custom_fbr_invoice_number, 236, "Edited"),
        )
        self.assertEqual((doc.result, doc.invoice_count), ("Balanced", 1))

    def test_lost_answer(self):
        """FBR has the invoice, ERPNext does not know its number."""
        lost, number = self.invoice(submit=True), self.fbr_number()
        self.process(lost, fbr_answer(http_status=500, body={"message": "Oops"}))
        self.queue_item(lost).db_set({"failure_type": UNCONFIRMED, "status": "Failed"})
        # Never sent, but with the same amount.
        unsent = self.invoice(submit=True)
        doc = self.compare((number, 236, "Valid"))
        self.assertEqual(
            self.get_kinds(doc), [(ONLY_AT_FBR, number, lost.name), (NOT_REPORTED, "", unsent.name)]
        )
        self.assertTrue(doc.differences[0].suggested)

        with self.set_user(self.user("Employee")):
            self.assertRaises(
                frappe.PermissionError, frappe.get_doc(doc.doctype, doc.name).enter_suggested_numbers
            )
        self.assertEqual(doc.enter_suggested_numbers(), {"entered": 1, "skipped": []})
        lost.reload()
        self.assertEqual((lost.custom_fbr_status, lost.custom_fbr_invoice_number), ("Valid", number))
        self.assertFalse(self.queue_item(lost))
        # The other one is still to be reported.
        self.assertEqual((doc.result, doc.match_count), ("Needs Attention", 1))
        self.assertEqual(self.get_kinds(doc), [(NOT_REPORTED, "", unsent.name)])

    def test_returns_that_never_go_to_fbr(self):
        """Not proposed for the number of a sale, and not something to do."""
        self.set_company(custom_fbr_return_posting="Do Not Post")
        doc, number = self.reported(), self.fbr_number(extra=9)
        note = make_return_doc(doc.doctype, doc.name).insert().submit()
        doc = self.compare((doc.custom_fbr_invoice_number, 236, "Valid"), (number, 236, "Valid"))
        self.assertEqual(self.get_kinds(doc), [(ONLY_AT_FBR, number, None)])
        self.assertNotIn(note.name, doc.differences[0].what_to_do)
        self.assertEqual(doc.without_number_count, 0)

    def test_invoices_without_a_number(self):
        reported, unsent = self.reported(), self.invoice(submit=True)
        listed = (reported.custom_fbr_invoice_number, 236, "Valid")
        doc = self.compare(listed)
        self.assertEqual((doc.result, doc.without_number_count), ("Needs Attention", 1))
        self.assertEqual(self.get_kinds(doc), [(NOT_REPORTED, "", unsent.name)])
        self.assertIn("Post to FBR", doc.differences[0].what_to_do)
        self.assertEqual(doc.differences[0].amount_here, 236)
        # Before the period, or none of FBR's business.
        unsent.db_set("posting_date", add_days(nowdate(), -1))
        self.invoice(submit=True, custom_submit_to_fbr=0)
        doc = self.compare(listed)
        self.assertEqual((doc.result, doc.without_number_count), ("Balanced", 0))

    def test_print(self):
        self.invoice(submit=True)
        doc = self.compare((self.fbr_number(), 77, "Valid"))
        page = frappe.get_print(doc.doctype, doc.name, "FBR Comparison Report", no_letterhead=1)
        for text in (self.company.name, ONLY_AT_FBR, NOT_REPORTED, "Needs Attention", "77.00"):
            self.assertIn(text, page)

    def test_numbers_that_cannot_be_entered(self):
        lost, number = self.invoice(submit=True), self.fbr_number()
        doc = self.compare((number, 236, "Valid"))
        self.process(lost, fbr_answer(number=self.fbr_number(extra=5)))
        result = doc.enter_suggested_numbers()
        self.assertEqual((result["entered"], result["skipped"][0][0]), (0, lost.name))
        self.assertIn("already has", result["skipped"][0][1])

    def test_reported_twice(self):
        doc, second = self.reported(), self.fbr_number(extra=60000)
        doc = self.compare((doc.custom_fbr_invoice_number, 236, "Valid"), (second, 236, "Valid"))
        self.assertEqual(self.get_kinds(doc), [(ONLY_AT_FBR, second, None)])
        self.assertIn("Reported twice?", doc.differences[0].what_to_do)

    def test_who_may_compare(self):
        doc = self.reported()
        file = frappe.get_doc(
            doctype="File",
            file_name="secret.csv",
            content=make_csv([HEADINGS, [doc.custom_fbr_invoice_number, "", "", "", 236, "Valid"]]),
            is_private=1,
        ).insert()
        with self.set_user(self.user("Accounts Manager")):
            # The file of somebody else.
            self.assertRaises(
                frappe.PermissionError,
                self.compare,
                (doc.custom_fbr_invoice_number, 236, "Valid"),
                file=file.file_url,
            )
            self.compare((doc.custom_fbr_invoice_number, 236, "Valid"))
            # The same file, uploaded by both of them, has one address and two records.
            own = frappe.get_doc(
                doctype="File", file_name="own.csv", content=file.get_content(), is_private=1
            ).insert()
            self.compare(file=own.file_url)
        self.assertRaisesRegex(
            frappe.ValidationError,
            "before To Date",
            self.compare,
            (doc.custom_fbr_invoice_number, 236, "Valid"),
            to_date=add_days(nowdate(), -1),
        )


class TestPurchases(ComparisonTestCase):
    def test_purchases(self):
        supplier = self._party("Supplier", "_FBR Supplier", tax_id=f"{SELLER}-9")
        numbers = [self.fbr_number(SELLER, extra=extra) for extra in range(5)]
        docs = [self.purchase(supplier, **{NUMBER_FIELD: number}) for number in numbers[:4]]
        waiting = self.purchase(supplier, rate=700)
        stranger = self.fbr_number("8765432")
        doc = self.compare(
            (numbers[0], 1180, "Valid"),
            (numbers[1], 1000, "Cancelled"),
            (numbers[2], 5, "Valid"),
            (numbers[4], 826, "Valid"),
            (stranger, 50, "Valid"),
            kind="Purchases",
        )
        self.assertEqual(
            self.get_kinds(doc),
            [
                (ONLY_AT_FBR, numbers[4], waiting.name),
                (ONLY_AT_FBR, stranger, None),
                (ONLY_HERE, numbers[3], docs[3].name),
                (STATUS_DIFFERS, numbers[1], docs[1].name),
                (OTHER_AMOUNT, numbers[2], docs[2].name),
            ],
        )
        self.assertIn("8765432", doc.differences[1].what_to_do)
        # The buyer in FBR's list is this Company itself.
        self.assertEqual([row.party for row in doc.differences[:2]], ["_FBR Supplier", None])
        self.assertEqual(
            [frappe.db.get_value("Purchase Invoice", row.name, MATCH_FIELD) for row in docs],
            [MATCHES, "Cancelled at FBR", "Amount Differs", NOT_IN_LIST],
        )
        self.assertEqual(doc.enter_suggested_numbers()["entered"], 1)
        waiting.reload()
        self.assertEqual((waiting.get(NUMBER_FIELD), waiting.get(MATCH_FIELD)), (numbers[4], MATCHES))

    def test_returned_goods(self):
        """The list does not say which numbers are notes of the supplier."""
        supplier = self._party("Supplier", "_FBR Supplier", tax_id=SELLER)
        number = self.fbr_number(SELLER)
        original = self.purchase(supplier, **{NUMBER_FIELD: number})
        note = make_return_doc(original.doctype, original.name)
        note.update({NUMBER_FIELD: "", "bill_no": "CN-1"})
        note.insert().submit()
        listed, other = (number, 1180, "Valid"), self.fbr_number(SELLER, extra=1)
        doc = self.compare(listed, (other, 1180, "Valid"), kind="Purchases")
        self.assertEqual(self.get_kinds(doc), [(ONLY_AT_FBR, other, None)])
        self.assertIn(f"their note for the return {note.name}", doc.differences[0].what_to_do)
        doc = self.compare(listed, (other, -1180, "Valid"), kind="Purchases")
        self.assertEqual(self.get_kinds(doc), [(ONLY_AT_FBR, other, note.name)])

    def test_purchases_without_a_number(self):
        """Counted, but the supplier may not have to give one."""
        supplier = self._party("Supplier", "_FBR Supplier", tax_id=SELLER)
        number = self.fbr_number(SELLER)
        self.purchase(supplier, **{NUMBER_FIELD: number})
        self.purchase(supplier, rate=700)
        self.purchase(self._party("Supplier", "_FBR Small Shop"), rate=50)
        doc = self.compare((number, 1180, "Valid"), kind="Purchases")
        self.assertEqual((doc.result, doc.without_number_count), ("Balanced", 1))

    def test_checks_before_the_tax_return(self):
        start = get_first_day(add_months(nowdate(), -1))
        self.set_company(custom_fbr_reporting_since=start)

        def get_states():
            tax_return = get_dashboard(self.company.name)["tax_return"]
            self.assertEqual(getdate(tax_return["from_date"]), getdate(start))
            return [check["state"] for check in tax_return["checks"]]

        self.assertEqual(get_states(), ["done", "missing", "missing", "missing", "done", "missing"])
        supplier = self._party("Supplier", "_FBR Supplier", tax_id=SELLER)
        self.purchase(supplier, posting_date=start)
        self.invoice(submit=True).db_set("posting_date", start)
        period = {"from_date": start, "to_date": get_last_day(start)}
        self.compare((self.fbr_number(), 5, "Valid"), **period)
        self.compare((self.fbr_number(SELLER), 5, "Cancelled"), kind="Purchases", **period)
        self.assertEqual(get_states(), ["open", "missing", "open", "done", "open", "missing"])
