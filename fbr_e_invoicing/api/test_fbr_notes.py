import frappe
from erpnext.controllers.sales_and_purchase_return import make_return_doc
from frappe.utils import nowdate

from fbr_e_invoicing.api.fbr_notes import get_debit_note_data
from fbr_e_invoicing.api.fbr_print import get_fbr_print_data
from fbr_e_invoicing.api.fbr_purchase import NUMBER_FIELD
from fbr_e_invoicing.api.fbr_test_case import FBRTestCase, fbr_answer

REASON = "Return of goods"


class NoteTestCase(FBRTestCase):
    def give_back(self, doc, qty, submit=True, **values):
        note = make_return_doc(doc.doctype, doc.name)
        for row in note.items:
            row.qty = -qty
            if doc.doctype == "Purchase Invoice":
                row.received_qty = -qty
        note.payment_schedule = []
        note.update({"custom_fbr_note_reason": REASON, **values})
        note.insert()
        return note.submit() if submit else note

    def get_rows(self, changes):
        return [(row.label, row.value, row.tax) for row in changes]


class TestDebitNote(NoteTestCase):
    """Rule 20: the buyer returns goods."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.supplier = cls._party("Supplier", f"_FBR Supplier {cls.company.abbr}", tax_id="3456789")

    def bought(self, **values):
        items = [{"item_code": self.item, "qty": 10, "rate": 100}]
        return self.purchase(self.supplier, items=items, bill_no="CE-2291", **values)

    def test_returned_goods(self):
        number = self.fbr_number(seller="3456789")
        purchase = self.bought(**{NUMBER_FIELD: number})
        note = self.give_back(purchase, 2, bill_no="CN-118", bill_date=nowdate())
        data = get_debit_note_data(note)
        self.assertEqual((data.title, data.notice, data.reason), ("DEBIT NOTE", "", REASON))
        self.assertEqual((data.value, data.tax, data.other, data.total), (200, 36, 0, 236))
        self.assertEqual((data["items"][0].qty, data["items"][0].rate, data["items"][0].tax), (2, 18, 36))
        self.assertEqual((data.original.number, data.original.fbr_number), ("CE-2291", number))
        self.assertEqual((data.supplier_numbers.ntn, data.credit_note.number), ("3456789", "CN-118"))
        page = frappe.get_print(note.doctype, note.name, "FBR Debit Note", no_letterhead=1)
        for text in ("DEBIT NOTE", "CE-2291", number, "CN-118", REASON, "Signature and Seal", "0101.2100"):
            self.assertIn(text, page)

    def test_second_note(self):
        purchase = self.bought()
        self.give_back(purchase, 2)
        # Notes that somebody has not submitted do not count.
        self.give_back(purchase, 1, submit=False)
        self.assertEqual(
            self.get_rows(get_debit_note_data(self.give_back(purchase, 3)).changes),
            [
                ("Original Invoice", 1000, 180),
                ("Earlier Notes", -200, -36),
                ("This Note", -300, -54),
                ("Revised", 500, 90),
            ],
        )

    def test_first_note_does_not_change_later(self):
        purchase = self.bought()
        first = self.give_back(purchase, 2)
        self.give_back(purchase, 3)
        self.assertEqual(self.get_rows(get_debit_note_data(first).changes)[-1], ("Revised", 800, 144))

    def test_tax_booked_as_cost(self):
        taxes = (("GST 18%", 18), ("Tax Deducted at Source", 1))
        names = [name for name, _rate in taxes if self.account(name)]
        purchase = self.bought(taxes=[(name, rate) for name, rate in taxes if name in names])
        data = get_debit_note_data(self.give_back(purchase, 1))
        self.assertEqual((data.value, data.tax), (100, 18))
        self.assertEqual(data.total, data.value + data.tax + data.other)

    def test_not_a_return(self):
        purchase = self.bought()
        self.assertEqual(get_debit_note_data(purchase).notice, "THIS PURCHASE INVOICE IS NOT A RETURN")
        page = frappe.get_print(purchase.doctype, purchase.name, "FBR Debit Note", no_letterhead=1)
        self.assertIn("IS NOT A RETURN", page)


class TestCreditNote(NoteTestCase):
    """Rule 21: the seller changes what an invoice said."""

    def test_changes(self):
        doc = self.invoice(items=[{"item_code": self.item, "qty": 10, "rate": 100}], submit=True)
        self.process(doc, fbr_answer(number=self.fbr_number()))
        note = self.give_back(doc, 4)
        data = get_fbr_print_data(note)
        self.assertEqual((data.title, data.number_label), ("CREDIT NOTE", "Credit Note No"))
        self.assertEqual(
            self.get_rows(data.note.changes),
            [("Original Invoice", 1000, 180), ("This Note", -400, -72), ("Revised", 600, 108)],
        )
        page = frappe.get_print(note.doctype, note.name, "FBR Sales Invoice", no_letterhead=1)
        for text in ("Revised", "Signature and Seal", REASON, doc.name):
            self.assertIn(text, page)

    def test_nobody_pays_a_credit_note(self):
        self.set_company(
            custom_fbr_payment_details="Example Bank",
            custom_fbr_print_income_tax_note=1,
            custom_fbr_income_tax_note="Withhold this",
        )
        doc = self.invoice(submit=True, terms="<p>Pay at once.</p>")
        note = self.give_back(doc, 1, terms="<p>Pay at once.</p>")
        for text in ("Example Bank", "Withhold this", "Pay at once."):
            for invoice, count in ((doc, 1), (note, 0)):
                page = frappe.get_print(invoice.doctype, invoice.name, "FBR Sales Invoice", no_letterhead=1)
                self.assertEqual(page.count(text), count)
