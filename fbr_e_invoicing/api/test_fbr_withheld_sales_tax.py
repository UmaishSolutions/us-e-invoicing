import frappe
from frappe.utils import add_days, get_first_day, nowdate

from fbr_e_invoicing.api.fbr_purchase import get_purchases
from fbr_e_invoicing.api.fbr_taxpayer import ACTIVE, INACTIVE, NOT_REGISTERED, STATUS_FIELD
from fbr_e_invoicing.api.fbr_test_case import FBRTestCase
from fbr_e_invoicing.api.fbr_withheld_sales_tax import (
    CHOICE_FIELD,
    COMPANY_FIELD,
    OF_VALUE,
    ROW_FIELD,
    RULE_FIELD,
)
from fbr_e_invoicing.fbr_e_invoicing.report.fbr_input_tax_report.fbr_input_tax_report import execute

ACCOUNT = "Sales Tax Withheld from Suppliers"
SERVICE_ACCOUNT = "Sales Tax on Services Withheld from Suppliers"


class TestWithheldSalesTax(FBRTestCase):
    def setUp(self):
        super().setUp()
        company = frappe.get_doc("Company", self.company.name)
        company.set(COMPANY_FIELD, 1)
        company.save()
        self.supplier = self.new_supplier("_FBR Unregistered", NOT_REGISTERED)

    def new_supplier(self, name, status=None, tax_id="2345678", **values):
        supplier = self._party("Supplier", name, tax_id=tax_id, **values)
        frappe.db.set_value("Supplier", supplier, STATUS_FIELD, status)
        return supplier

    def get_rows(self, doc):
        return {
            frappe.get_cached_value("Account", row.account_head, "account_name"): row
            for row in doc.taxes
            if row.get(ROW_FIELD)
        }

    def get_withheld(self, doc):
        """What was kept back in rupees. The books have to agree."""
        rows = self.get_rows(doc)
        amounts = {name: row.base_tax_amount_after_discount_amount for name, row in rows.items()}
        for name, row in rows.items():
            entries = frappe.get_all(
                "GL Entry",
                filters={"voucher_no": doc.name, "account": row.account_head, "is_cancelled": 0},
                fields=["debit", "credit"],
            )
            if doc.docstatus == 1:
                self.assertEqual(sum(entry.credit - entry.debit for entry in entries), amounts[name])
        return amounts

    def test_company_gets_its_accounts(self):
        company = frappe.get_doc("Company", self.company.name)
        self.assertEqual(company.custom_fbr_sales_tax_withheld_account, self.account(ACCOUNT))
        self.assertEqual(company.custom_fbr_service_tax_withheld_account, self.account(SERVICE_ACCOUNT))
        # Those that were deleted come back.
        frappe.db.set_value("Company", company.name, "custom_fbr_sales_tax_withheld_account", None)
        frappe.delete_doc("Account", self.account(ACCOUNT))
        company.reload()
        company.save()
        self.assertEqual(company.custom_fbr_sales_tax_withheld_account, self.account(ACCOUNT))

    def test_five_percent_of_goods_from_somebody_who_is_not_active(self):
        doc = self.purchase(self.supplier, taxes=())
        self.assertEqual(self.get_withheld(doc), {ACCOUNT: 50})
        self.assertEqual((doc.grand_total, doc.outstanding_amount), (950, 950))
        self.assertEqual(doc.get(RULE_FIELD), OF_VALUE)
        self.assertEqual(sum(row.payment_amount for row in doc.payment_schedule), 950)

        for name, status, tax_id, withheld in (
            ("_FBR Active", ACTIVE, "2345678", {}),
            ("_FBR Inactive", INACTIVE, "2345678", {ACCOUNT: 50}),
            ("_FBR Unknown", None, "2345678", {}),
            ("_FBR No Number", None, None, {ACCOUNT: 50}),
        ):
            supplier = self.new_supplier(name, status, tax_id)
            self.assertEqual(self.get_withheld(self.purchase(supplier)), withheld, name)
        abroad = self.new_supplier("_FBR Abroad", None, None, country="China")
        self.assertEqual(self.get_withheld(self.purchase(abroad)), {})

        self.set_company(**{COMPANY_FIELD: 0})
        self.assertEqual(self.get_withheld(self.purchase(self.supplier)), {})

    def test_only_taxable_goods_count(self):
        def buy(*items, **values):
            doc = self.purchase(
                self.supplier,
                taxes=(),
                submit=False,
                items=[{"item_code": item, "qty": 1, "rate": 1000} for item in items],
                **values,
            )
            return self.get_withheld(doc)

        service = self._item("_FBR Consulting", None, custom_hs_code=None)
        fuel = self._item("_FBR Fuel", "Petroleum Products")
        priced = self._item("_FBR Soap", "3rd Schedule Goods", custom_fbr_retail_price=1500)
        for code in ("9815.2000", "2710.1210", "1511.9030"):
            if not frappe.db.exists("HS Code", code):
                frappe.get_doc(doctype="HS Code", code_number=code).insert()
        others = [
            self._item(f"_FBR {code}", None, custom_hs_code=code)
            for code in ("9815.2000", "2710.1210", "1511.9030")
        ]
        self.assertEqual(buy(self.item, service, fuel, priced, *others), {ACCOUNT: 50})
        self.assertEqual(buy(service), {})
        # Who chooses it knows what was bought.
        self.assertEqual(buy(service, **{CHOICE_FIELD: OF_VALUE}), {ACCOUNT: 50})
        stock = self._item("_FBR Stock", None, custom_hs_code=None, is_stock_item=1)
        self.assertEqual(buy(stock), {ACCOUNT: 50})

    def test_part_of_the_sales_tax(self):
        active = self.new_supplier("_FBR Active", ACTIVE)
        for choice, withheld in (
            ("Whole Sales Tax", 180),
            ("80% of the Sales Tax", 144),
            ("1/5 of the Sales Tax", 36),
            ("1/10 of the Sales Tax", 18),
        ):
            doc = self.purchase(active, **{CHOICE_FIELD: choice})
            self.assertEqual(self.get_withheld(doc), {ACCOUNT: withheld})
            self.assertEqual(doc.grand_total, 1180 - withheld)
        # Further tax is another tax, and nothing is kept back twice.
        doc = self.purchase(
            active, taxes=(("GST 18%", 18), ("Further Tax 4%", 4)), **{CHOICE_FIELD: "Whole Sales Tax"}
        )
        self.assertEqual(self.get_withheld(doc), {ACCOUNT: 180})
        self.assertEqual(self.get_withheld(self.purchase(self.supplier, **{CHOICE_FIELD: "Nothing"})), {})

    def test_tax_of_a_province_goes_to_the_province(self):
        [account] = frappe.get_all(
            "Account",
            filters={
                "company": self.company.name,
                "account_name": ["like", "%Service%16%"],
                "is_group": 0,
                "root_type": "Liability",
            },
            pluck="account_name",
            limit=1,
        )
        doc = self.purchase(self.supplier, taxes=((account, 16),), **{CHOICE_FIELD: "Whole Sales Tax"})
        self.assertEqual(self.get_withheld(doc), {SERVICE_ACCOUNT: 160})

    def test_amount_follows_the_invoice(self):
        doc = self.purchase(self.supplier, submit=False)
        name = self.get_rows(doc)[ACCOUNT].name
        self.assertEqual(doc.grand_total, 1130)
        doc.items[0].rate = 2000
        doc.save()
        self.assertEqual(self.get_withheld(doc), {ACCOUNT: 100})
        self.assertEqual(self.get_rows(doc)[ACCOUNT].name, name)
        # It stays the last one, and what somebody deletes comes back.
        doc.append("taxes", {**doc.taxes[0].as_dict(), "name": None, "idx": None, "rate": 1})
        doc.save()
        self.assertEqual([row.get(ROW_FIELD) for row in doc.taxes], [0, 0, 1])
        self.assertEqual([row.idx for row in doc.taxes], [1, 2, 3])
        doc.taxes = doc.taxes[:1]
        doc.save()
        self.assertEqual(self.get_withheld(doc), {ACCOUNT: 100})
        doc.set(CHOICE_FIELD, "Nothing")
        doc.save()
        self.assertEqual((self.get_withheld(doc), doc.grand_total), ({}, 2360))
        self.assertFalse(doc.get(RULE_FIELD))

    def test_discount_is_about_the_whole_supply(self):
        doc = self.purchase(self.supplier, taxes=(), additional_discount_percentage=10)
        self.assertEqual((doc.discount_amount, doc.additional_discount_percentage), (100, 10))
        self.assertEqual(self.get_withheld(doc), {ACCOUNT: 45})
        self.assertEqual(doc.grand_total, 855)

    def test_paid_at_once(self):
        cash = frappe.db.get_value("Account", {"company": self.company.name, "account_type": "Cash"})
        doc = self.purchase(
            self.supplier,
            taxes=(),
            submit=False,
            is_paid=1,
            mode_of_payment="Cash",
            cash_bank_account=cash,
            paid_amount=1000,
        )
        self.assertEqual((doc.paid_amount, doc.base_paid_amount, doc.outstanding_amount), (950, 950, 0))
        doc.items[0].rate = 2000
        doc.paid_amount = 2000
        doc.save()
        self.assertEqual((doc.paid_amount, doc.outstanding_amount), (1900, 0))
        doc.submit()
        self.assertEqual(self.get_withheld(doc), {ACCOUNT: 100})
        self.assertEqual(doc.outstanding_amount, 0)

    def test_another_currency(self):
        payable = frappe.get_doc("Account", {"company": self.company.name, "account_type": "Payable"})
        creditors = frappe.copy_doc(payable).update({"account_name": "_FBR USD", "account_currency": "USD"})
        values = {"currency": "USD", "conversion_rate": 280, "credit_to": creditors.insert().name}
        doc = self.purchase(self.supplier, taxes=(), rate=100, submit=False, **values)
        [row] = self.get_rows(doc).values()
        self.assertEqual((row.tax_amount, row.base_tax_amount), (5, 1400))

    def test_income_tax_is_withheld_as_before(self):
        category = frappe.get_all(
            "Tax Withholding Account",
            filters={"company": self.company.name, "parent": ["like", "%153(1)(a)%"]},
            pluck="parent",
        )[0]
        without = self.new_supplier("_FBR Active", ACTIVE)
        amounts = {}
        for supplier in (without, self.supplier):
            frappe.db.set_value("Supplier", supplier, "tax_withholding_category", category)
            doc = self.purchase(
                supplier,
                rate=100000,
                submit=False,
                apply_tds=1,
                items=[
                    {
                        "item_code": self.item,
                        "qty": 1,
                        "rate": 100000,
                        "apply_tds": 1,
                        "tax_withholding_category": category,
                    }
                ],
            )
            # Also when it is saved again.
            doc.save()
            doc.submit()
            amounts[supplier] = sum(
                row.base_tax_amount for row in doc.taxes if row.is_tax_withholding_account
            )
            self.assertEqual(
                doc.grand_total, 118000 - amounts[supplier] - sum(self.get_withheld(doc).values())
            )
        self.assertEqual(self.get_withheld(doc), {ACCOUNT: 5000})
        self.assertGreater(amounts[without], 0)
        self.assertEqual(amounts[without], amounts[self.supplier])

    def test_return_takes_the_same_back(self):
        from erpnext.controllers.sales_and_purchase_return import make_return_doc

        doc = self.purchase(self.supplier, taxes=(), items=[{"item_code": self.item, "qty": 4, "rate": 1000}])
        self.assertEqual(self.get_withheld(doc), {ACCOUNT: 200})
        # It does not matter what the supplier or the Company is today.
        frappe.db.set_value("Supplier", self.supplier, STATUS_FIELD, ACTIVE)
        self.set_company(**{COMPANY_FIELD: 0})
        note = make_return_doc("Purchase Invoice", doc.name)
        note.items[0].qty = -1
        note.submit()
        self.assertEqual(self.get_withheld(note), {ACCOUNT: -50})
        self.assertEqual(note.grand_total, -950)
        print_data = frappe.get_attr("fbr_e_invoicing.api.fbr_notes.get_debit_note_data")(note)
        self.assertEqual((print_data.total, print_data.other), (1000, 0))

    def test_return_of_what_somebody_has_chosen(self):
        """5% of a service, because somebody knew better than the item."""
        from erpnext.controllers.sales_and_purchase_return import make_return_doc

        service = self._item("_FBR Consulting", None, custom_hs_code=None)
        items = [{"item_code": service, "qty": 4, "rate": 1000}]
        doc = self.purchase(self.supplier, taxes=(), items=items, **{CHOICE_FIELD: OF_VALUE})
        self.assertEqual(self.get_withheld(doc), {ACCOUNT: 200})
        note = make_return_doc("Purchase Invoice", doc.name)
        note.items[0].qty = -1
        note.submit()
        self.assertEqual(self.get_withheld(note), {ACCOUNT: -50})

    def test_deduction_by_hand_does_not_lower_the_income_tax(self):
        self.set_company(**{COMPANY_FIELD: 0})
        category = {"tax_withholding_category": "WHT 153(1)(a) Goods"}
        supplier = self.new_supplier("_FBR Taxed", ACTIVE, **category)
        by_hand = {
            "category": "Total",
            "add_deduct_tax": "Deduct",
            "charge_type": "Actual",
            "account_head": self.account(ACCOUNT),
            "description": "Withheld",
            "tax_amount": 3600,
        }
        amounts = []
        for more in ([], [by_hand]):
            doc = self.purchase(supplier, rate=100000, submit=False, apply_tds=1)
            for row in more:
                doc.append("taxes", row)
            doc.save()
            amounts.append(sum(row.tax_amount for row in doc.taxes if row.is_tax_withholding_account))
        self.assertGreater(amounts[0], 0)
        self.assertEqual(amounts[0], amounts[1])

    def test_what_is_pointed_out(self):
        def save(supplier, **values):
            frappe.clear_messages()
            doc = self.purchase(supplier, submit=False, **values)
            first = " ".join(message["message"] for message in frappe.get_message_log())
            frappe.clear_messages()
            doc.save()
            return first, " ".join(message["message"] for message in frappe.get_message_log())

        first, second = save(self.supplier)
        self.assertIn("5% of the value", first)
        self.assertNotIn("5% of the value", second)
        first, second = save(self.new_supplier("_FBR Unknown"))
        self.assertIn("not known whether", first)
        self.assertNotIn("not known whether", second)
        self.assertNotIn("active taxpayer", save(self.supplier, **{CHOICE_FIELD: "Nothing"})[0])

    def test_report_and_certificate(self):
        doc = self.purchase(self.supplier)
        self.set_company(**{COMPANY_FIELD: 0})
        missed = self.purchase(self.supplier)
        rows = {row.name: row for row in get_purchases(self.company.name, nowdate(), nowdate())}
        self.assertEqual((rows[doc.name].sales_tax_withheld, rows[doc.name].not_withheld), (50, 0))
        self.assertEqual((rows[missed.name].sales_tax_withheld, rows[missed.name].not_withheld), (0, 50))
        self.assertNotIn("not withheld", " ".join(rows[missed.name].problems))
        self.set_company(**{COMPANY_FIELD: 1})
        filters = {"company": self.company.name, "from_date": nowdate(), "to_date": nowdate()}
        _columns, data, *_others, summary = execute(filters)
        self.assertIn(
            "50.00 was not withheld", next(row for row in data if row.name == missed.name).what_to_check
        )
        self.assertIn(("Withheld for FBR", 50), [(row["label"], row["value"]) for row in summary])
        data = execute({**filters, "only_withheld": 1})[1]
        self.assertEqual([row.name for row in data], [doc.name])

        for document, text in ((doc, "It is paid to FBR"), (missed, "NO SALES TAX WAS WITHHELD")):
            html = frappe.get_print("Purchase Invoice", document.name, "FBR Sales Tax Certificate")
            self.assertIn(text, html)
            self.assertIn("_FBR Unregistered", html)

    def test_dashboard_says_what_to_pay(self):
        from fbr_e_invoicing.api.fbr_dashboard import get_return_checks

        last_month = add_days(get_first_day(nowdate()), -5)
        self.purchase(self.supplier, posting_date=last_month)
        self.assertEqual(get_return_checks(self.company.name)["withheld"], 50)
        self.set_company(**{COMPANY_FIELD: 0})
        self.purchase(self.supplier, posting_date=last_month)
        checks = get_return_checks(self.company.name)["checks"]
        self.assertTrue([check for check in checks if "without withholding sales tax: 1" in check["text"]])
