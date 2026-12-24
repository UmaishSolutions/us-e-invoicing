import frappe
from frappe.utils import add_days, add_months, nowdate

from fbr_e_invoicing.api.fbr_purchase import (
    MATCH_FIELD,
    MATCHES,
    NOT_IN_LIST,
    NUMBER_FIELD,
    get_input_taxes,
    get_number_problems,
    get_purchased_items,
    get_purchases,
    get_seller,
    is_unknown_input_tax,
    read_invoice_number,
)
from fbr_e_invoicing.api.fbr_taxpayer import (
    ACTIVE,
    FILER_FIELD,
    INACTIVE,
    NON_FILER,
    NOT_REGISTERED,
    STATUS_FIELD,
)
from fbr_e_invoicing.api.fbr_test_case import FBRTestCase
from fbr_e_invoicing.fbr_e_invoicing.report.fbr_input_tax_report.fbr_input_tax_report import execute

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
        self.assertEqual(get_number_problems(number, [f"{SELLER}-9", None], "1234567-8"), [])
        self.assertIn(SELLER, get_number_problems(number, ["8765432", None], "1234567-8")[0])
        self.assertIn("own Company", get_number_problems(number, [], SELLER)[0])
        self.assertIn("PINV-1", get_number_problems(number, [], None, ["PINV-1"])[0])
        # A person can be registered with a CNIC and be known here by an NTN, until the CNIC is entered.
        number = self.fbr_number("3520112345671")
        self.assertEqual(get_number_problems(number, [SELLER, None], "1234567-8"), [])
        self.assertEqual(get_number_problems(number, [SELLER, "35201-1234567-1"], "1234567-8"), [])
        self.assertTrue(get_number_problems(number, [SELLER, "35201-7654321-1"], "1234567-8"))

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

    def test_tax_that_belongs_to_the_value_of_goods(self):
        """`Valuation and Total`: ERPNext adds the tax on stock to its value, and nobody claims it."""
        stock = self._item("_FBR Stock", None, is_stock_item=1)
        doc = self.purchase(
            self.supplier,
            items=[
                {"item_code": self.item, "qty": 1, "rate": 1000},
                {
                    "item_code": stock,
                    "qty": 1,
                    "rate": 500,
                    "warehouse": frappe.db.get_value(
                        "Warehouse", {"company": self.company.name, "is_group": 0}
                    ),
                },
            ],
            submit=False,
        )
        doc.taxes[0].category = "Valuation and Total"
        doc.save()
        self.assertEqual(get_input_taxes([doc.name])[doc.name]["sales_tax"], 180)
        items = get_purchased_items([doc.name])[doc.name]
        self.assertEqual([(row.sales_tax, row.rate) for row in items], [(180, 18), (0, 0)])

    def test_accounts_that_nobody_has_named(self):
        for name, root_type, account_type, unknown in (
            ("Input VAT on Goods", "Asset", "Chargeable", True),
            ("Input VAT on Goods 2", "Asset", "Tax", False),
            ("Advance Income Tax", "Asset", "Chargeable", False),
            ("Customs Duty", "Asset", "Chargeable", False),
            ("Freight", "Expense", "Chargeable", False),
        ):
            account = self.new_account(name, root_type, account_type=account_type)
            self.assertEqual(is_unknown_input_tax(account), unknown, name)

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

    def pay_by_journal(self, doc, account, date=None):
        amount = doc.outstanding_amount
        cost_center = frappe.db.get_value("Company", self.company.name, "cost_center")
        return (
            frappe.get_doc(
                doctype="Journal Entry",
                company=self.company.name,
                posting_date=date or nowdate(),
                accounts=[
                    {
                        "account": doc.credit_to,
                        "party_type": "Supplier",
                        "party": doc.supplier,
                        "debit_in_account_currency": amount,
                        "reference_type": doc.doctype,
                        "reference_name": doc.name,
                        "cost_center": cost_center,
                    },
                    {
                        "account": account,
                        "credit_in_account_currency": amount,
                        "cost_center": cost_center,
                    },
                ],
            )
            .insert()
            .submit()
        )

    def test_paid_in_cash_by_journal_entry(self):
        doc = self.purchase(self.supplier, rate=60000, **{NUMBER_FIELD: self.fbr_number(SELLER)})
        self.assertEqual(self.get_problems(doc), "")
        self.pay_by_journal(doc, self.account("Cash"))
        self.assertIn("above Rs 50,000", self.get_problems(doc))

    def test_paid_too_late(self):
        doc = self.purchase(self.supplier, rate=60000, **{NUMBER_FIELD: self.fbr_number(SELLER)})
        bank = self.new_account("_FBR Bank", "Asset", account_type="Bank")
        self.pay_by_journal(doc, bank)
        self.assertEqual(self.get_problems(doc), "")
        doc.db_set("bill_date", add_days(nowdate(), -181))
        self.assertIn("within 180 days", self.get_problems(doc))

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
        # A person without an NTN.
        frappe.db.set_value(
            "Supplier",
            self.supplier,
            {"tax_id": "", "custom_cnic": "35201-1234567-1", FILER_FIELD: NON_FILER},
        )
        rows = execute(filters)[1]
        self.assertEqual({(row.tax_id, row.filer_status) for row in rows}, {("3520112345671", NON_FILER)})
        self.assertEqual(execute({"company": self.company.name})[1], [])
        with self.set_user(self.user("Employee")):
            self.assertRaises(frappe.PermissionError, execute, filters)
