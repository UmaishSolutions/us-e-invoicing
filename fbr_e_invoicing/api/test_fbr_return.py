from unittest.mock import patch

import frappe
from frappe.utils import add_days, add_months, flt, get_first_day, get_last_day, getdate, nowdate

from fbr_e_invoicing.api import fbr_return
from fbr_e_invoicing.api.fbr_annex import ANNEX_A, ANNEX_C, COLUMNS
from fbr_e_invoicing.api.fbr_dashboard import RETURN, get_return_checks
from fbr_e_invoicing.api.fbr_deadlines import DEADLINE
from fbr_e_invoicing.api.fbr_test_case import FBRTestCase, LiveTestCase
from fbr_e_invoicing.api.fbr_validation import get_pos_fee_row
from fbr_e_invoicing.fbr_e_invoicing.report.fbr_input_tax_report import fbr_input_tax_report
from fbr_e_invoicing.fbr_e_invoicing.report.fbr_sales_tax_report import fbr_sales_tax_report

REDUCED, EXEMPT = "Goods at Reduced Rate", "Exempt goods"


class ReturnTestCase(FBRTestCase):
    def setUp(self):
        super().setUp()
        self.supplier = self._party("Supplier", "_FBR Return Supplier", tax_id="1112223")

    def make(self, submit=False, **values):
        doc = frappe.get_doc(
            {"doctype": RETURN, "company": self.company.name, "from_date": nowdate(), **values}
        ).insert()
        return doc.submit() if submit else doc

    def rows(self, doc, column="sales_tax"):
        """{row: amount} of the rows that say something."""
        return {line.row: line.get(column) for line in doc.lines if line.get(column)}

    def export(self):
        name = self._party("Customer", "_FBR Buyer Abroad")
        address = frappe.get_doc(
            doctype="Address",
            address_title=name,
            address_type="Billing",
            address_line1="1 High Street",
            city="Dubai",
            country="United Arab Emirates",
            links=[{"link_doctype": "Customer", "link_name": name}],
        ).insert()
        return self.invoice(
            items=[{"item_code": self.item, "qty": 2, "rate": 100}],
            taxes=(),
            custom_submit_to_fbr=0,
            customer=name,
            customer_address=address.name,
            submit=True,
        )

    def account_of(self, name, parent_of, **values):
        parent = frappe.db.get_value("Account", self.account(parent_of), "parent_account")
        return (
            frappe.get_doc(
                {
                    "doctype": "Account",
                    "company": self.company.name,
                    "account_name": name,
                    "parent_account": parent,
                    **values,
                }
            )
            .insert()
            .name
        )


class TestReturn(ReturnTestCase):
    def test_rows_that_people_can_adjust(self):
        meta = frappe.get_meta("FBR Sales Tax Return Adjustment")
        self.assertEqual(meta.get_field("row").options.split("\n"), ["", *fbr_return.ADJUSTABLE])
        rows = [row for part in fbr_return.ROWS.values() for row, *_rest in part]
        self.assertEqual(len(rows), len(set(rows)))
        self.assertLessEqual(fbr_return.CALCULATED, set(rows))

    def test_figures_come_from_the_invoices(self):
        self.invoice(submit=True)
        self.invoice(taxes=(("GST 18%", 18), ("Further Tax 4%", 4)), submit=True)
        self.purchase(self.supplier, rate=500)
        doc = self.make()
        self.assertEqual(
            self.rows(doc),
            {
                **{"1": 90, "5": 90, "8": 90},
                **{"9": 72, "15": 72, "17": 72, "23a": 8},
                # Section 8B(1): not more than 90% of the output tax.
                **{"25": 64.8, "26": 25.2, "28": 25.2, "30": 25.2},
                **{"32": 15.2, "35": 15.2, "37": 15.2},
            },
        )
        self.assertEqual(self.rows(doc, "gross_value"), {"1": 500, "9": 400})
        self.assertEqual(self.rows(doc, "taxable_value"), {"1": 500, "9": 400})
        self.assertEqual(
            (doc.output_tax, doc.admissible_credit, doc.balance_payable, doc.credit_carried_forward),
            (72, 64.8, 15.2, 25.2),
        )
        doc.no_input_tax_limit = 1
        doc.save()
        self.assertEqual((doc.balance_payable, doc.credit_carried_forward), (8, 18))

    def test_sales_that_have_a_row_of_their_own(self):
        reduced, exempt = (self._item(f"_FBR {name}", name) for name in (REDUCED, EXEMPT))
        template = self.template()
        self.invoice(
            items=[
                {"item_code": self.item, "qty": 1, "rate": 100, "item_tax_template": template},
                {"item_code": reduced, "qty": 1, "rate": 200, "item_tax_template": template},
            ],
            submit=True,
        )
        self.invoice(
            items=[{"item_code": exempt, "qty": 1, "rate": 300}],
            taxes=(),
            custom_submit_to_fbr=0,
            submit=True,
        )
        self.export()
        doc = self.make()
        self.assertEqual(self.rows(doc, "gross_value"), {"9": 600, "10": 200, "11": 200})
        self.assertEqual(self.rows(doc, "taxable_value"), {"9": 300, "10": 200})
        self.assertEqual(self.rows(doc)["9"], 54)
        # 300 of 800
        self.assertIn("37.5% of the sales are exempt", doc.to_check)

    def test_service_fee_of_integrated_tills(self):
        fee = get_pos_fee_row(self.company.name)
        self.assertEqual((fee["charge_type"], fee["tax_amount"]), ("Actual", 1))
        # The account is there from now on.
        self.assertEqual(get_pos_fee_row(self.company.name), fee)
        for _number in range(2):
            invoice = self.invoice()
            invoice.append("taxes", fee)
            invoice.save().submit()
            self.assertEqual(invoice.grand_total, 237)
        payable = self.account_of("Sales Tax Payable", "GST 18%")
        doc = self.make(payable_account=payable, submit=True)
        rows = self.rows(doc)
        self.assertEqual((rows["9"], rows["35a"], rows["35"], rows["37"]), (72, 2, 72, 72))
        self.assertRegex(doc.to_check, r"35a is not part of the balance in row 37: .*2\.00")
        # What is owed for it is on its own account already.
        self.assertNotIn(
            fee["account_head"], [row.account for row in fbr_return.make_journal_entry(doc.name).accounts]
        )
        with self.set_user(self.user("Sales User")), self.assertRaises(frappe.PermissionError):
            frappe.db.delete("Account", {"name": fee["account_head"]})
            get_pos_fee_row(self.company.name)

    def test_buyers_without_a_number(self):
        self.invoice(submit=True)
        self.assertNotIn("8(1)(m)", self.make().to_check or "")
        frappe.db.delete(RETURN)
        unnamed = self._party("Customer", "_FBR Return Unnamed")
        self.invoice(customer=unnamed, submit=True)
        text = self.make().to_check
        self.assertIn("50.0% of the sales went to unregistered customers", text)
        self.assertIn("8(1)(m)", text)

    def test_purchases_by_supplier(self):
        abroad = self._party("Supplier", "_FBR Return Abroad", country="China")
        small = self._party("Supplier", "_FBR Return Small")
        frappe.db.set_value("Supplier", small, "custom_fbr_taxpayer_status", "Not Registered")
        self.purchase(self.supplier)
        self.purchase(abroad, rate=2000)
        self.purchase(small, rate=300)
        self.purchase(small, rate=400, taxes=())
        doc = self.make()
        self.assertEqual(self.rows(doc, "gross_value"), {"1": 1000, "2": 700, "3": 2000})
        self.assertEqual(
            {row: self.rows(doc)[row] for row in ("1", "3", "5")}, {"1": 180, "3": 360, "5": 540}
        )
        self.assertIn("54.00 from suppliers who are not registered", doc.to_check)

    def test_purchases_that_fbr_does_not_have(self):
        found = self.purchase(self.supplier)
        frappe.db.set_value("Purchase Invoice", found.name, "custom_fbr_match", "Matches")
        missing = self.purchase(self.supplier, rate=500)
        frappe.db.set_value("Purchase Invoice", missing.name, "custom_fbr_match", "Not in FBR's List")
        self.invoice(items=[{"item_code": self.item, "qty": 100, "rate": 100}], submit=True)
        rows = self.rows(self.make())
        self.assertEqual((rows["5"], rows["7a"], rows["7c"], rows["8"]), (270, 90, 90, 180))

    def test_sales_tax_on_services_is_a_choice(self):
        account = self.account_of("PST on Services", "GST 18%", account_type="Tax")
        doc = self.purchase(self.supplier, taxes=())
        doc = frappe.copy_doc(doc)
        doc.docstatus = 0
        doc.append(
            "taxes",
            {
                **{"category": "Total", "add_deduct_tax": "Add", "charge_type": "On Net Total"},
                **{"account_head": account, "description": "PST", "rate": 16},
            },
        )
        doc.insert().submit()
        result = self.make()
        self.assertNotIn("5", self.rows(result))
        self.assertIn("160.00 of provincial sales tax", result.to_check)
        result.claim_service_tax = 1
        result.save()
        self.assertEqual(self.rows(result)["1"], 160)
        self.assertNotIn("provincial", result.to_check)

    def test_what_is_withheld(self):
        self.set_company(custom_fbr_withhold_sales_tax=1)
        company = frappe.get_doc("Company", self.company.name)
        company.save()
        frappe.db.set_value("Supplier", self.supplier, "custom_fbr_taxpayer_status", "Inactive")
        frappe.db.set_value("Item", self.item, "is_stock_item", 1)
        frappe.clear_document_cache("Item", self.item)
        self.addCleanup(frappe.clear_document_cache, "Item", self.item)
        purchase = self.purchase(self.supplier, custom_fbr_sales_tax_withholding="5% of the Value")
        self.assertEqual(purchase.grand_total, 1130)
        # The customer has kept 20 of the sales tax.
        self.journal({self.account("Sales Tax Withheld by Customers"): 20, self.account("Cash"): -20})
        self.invoice(submit=True)
        rows = self.rows(self.make())
        self.assertEqual((rows["16"], rows["17"], rows["22"]), (20, 16, 50))

    def journal(self, amounts, **values):
        return (
            frappe.get_doc(
                {
                    "doctype": "Journal Entry",
                    "company": self.company.name,
                    "posting_date": nowdate(),
                    "accounts": [
                        {
                            "account": account,
                            "debit_in_account_currency": max(amount, 0),
                            "credit_in_account_currency": max(-amount, 0),
                        }
                        for account, amount in amounts.items()
                    ],
                    **values,
                }
            )
            .insert()
            .submit()
        )

    def test_tax_that_is_on_no_invoice(self):
        self.journal({self.account("GST 18%"): 75, self.account("Cash"): -75})
        doc = self.make()
        self.assertIn("by Rs 75.00" if "Rs 75.00" in doc.to_check else "75.00", doc.to_check)
        self.assertNotIn("5", self.rows(doc))
        doc.append("adjustments", {"row": "3", "reason": "Goods declaration", "value": 400, "amount": 75})
        doc.save()
        self.assertEqual((self.rows(doc)["3"], self.rows(doc)["5"]), (75, 75))
        self.assertEqual(self.rows(doc, "taxable_value")["3"], 400)
        self.assertIn("Imports", doc.adjustments[0].description)

    def test_months_follow_each_other(self):
        last_month = add_months(get_first_day(nowdate()), -1)
        with patch.object(fbr_return, "get_data", return_value=[]):
            before = self.make(
                from_date=last_month,
                credit_brought_forward=1000,
                input_tax_limit=95,
                claim_service_tax=1,
                submit=True,
            )
        self.assertIn("no return" if not before.credit_brought_forward else "", before.to_check or "")
        self.assertEqual(before.credit_carried_forward, 1000)
        self.assertEqual(
            (getdate(before.from_date), getdate(before.to_date)), (last_month, get_last_day(last_month))
        )
        self.invoice(submit=True)
        doc = self.make()
        self.assertEqual(
            (doc.credit_brought_forward, doc.input_tax_limit, doc.claim_service_tax), (1000, 95, 1)
        )
        self.assertEqual((doc.balance_payable, doc.credit_carried_forward), (1.8, 965.8))
        self.assertNotIn("month before", doc.to_check)
        with self.assertRaises(frappe.DuplicateEntryError):
            self.make()

    def test_formulas_of_the_form(self):
        def calculate(limit=90, no_limit=0, forward=0, paid=0, refund=0, **amounts):
            tax = dict.fromkeys(fbr_return.DESCRIPTIONS, 0.0)
            tax.update({key.removeprefix("r"): amount for key, amount in amounts.items()})
            doc = frappe._dict(
                company=self.company.name,
                from_date=nowdate(),
                input_tax_limit=limit,
                no_input_tax_limit=no_limit,
                credit_brought_forward=forward,
                already_paid=paid,
                refund_claimed=refund,
            )
            fbr_return.apply_formulas(doc, tax)
            return {row: tax[row] for row in ("8", "15", "17", "25", "26", "30", "32", "37")}

        # Less input tax than the limit: all of it counts, and capital goods on top.
        result = calculate(r1=500, r4=300, r9=1000)
        self.assertEqual((result["25"], result["26"], result["32"]), (800, 0, 200))
        # More than the limit: then capital goods wait.
        result = calculate(r1=950, r4=300, r9=1000)
        self.assertEqual((result["25"], result["26"], result["32"]), (900, 350, 100))
        self.assertEqual(calculate(r1=950, r9=1000, limit=95)["32"], 50)
        self.assertEqual(calculate(r1=1250, r9=1000, no_limit=1)["30"], 250)
        # Customers have kept back more than is left. No credit is lost.
        result = calculate(r1=500, r4=300, r9=1000, r16=600)
        self.assertEqual((result["17"], result["25"], result["26"], result["32"]), (400, 700, 400, 0))
        # Goods came back, and what is owed anyway.
        result = calculate(r1=100, r9=-50, r22=70, r23a=5)
        self.assertEqual((result["25"], result["26"], result["32"]), (-50, 150, 75))
        self.assertEqual(calculate(r1=1250, r9=1000, refund=100)["30"], 250)
        self.assertEqual(calculate(r9=1000, paid=1200)["37"], -200)

    def test_figures_cannot_change_unseen(self):
        self.invoice(submit=True)
        doc = self.make()
        doc.reload()
        doc.run_method("onload")
        self.assertFalse(doc.get("__onload").is_outdated)
        self.invoice(submit=True)
        doc.run_method("onload")
        self.assertTrue(doc.get("__onload").is_outdated)
        with self.assertRaisesRegex(frappe.ValidationError, "Calculate Again"):
            doc.submit()
        doc = frappe.get_doc(RETURN, doc.name)
        doc.save()
        doc.submit()
        self.assertEqual(doc.balance_payable, 72)
        self.assertFalse(doc.is_outdated())

    def test_filing_settles_the_deadlines(self):
        frappe.db.delete(DEADLINE)
        period = {"from_date": get_first_day(nowdate()), "to_date": get_last_day(nowdate())}
        names = [
            frappe.get_doc(
                {
                    "doctype": DEADLINE,
                    "company": self.company.name,
                    "obligation": obligation,
                    "due_date": nowdate(),
                    **period,
                }
            )
            .insert()
            .name
            for obligation in ("Sales Tax Return", "Sales Tax Payment", "Sales Data (Annexes C and I)")
        ]
        self.invoice(submit=True)
        doc = self.make(submit=True)
        doc.filed_on = add_days(nowdate(), 1)
        with self.assertRaisesRegex(frappe.ValidationError, "future"):
            doc.save()
        doc.reload()
        doc.filed_on = nowdate()
        doc.save()
        self.assertEqual(
            [frappe.db.get_value(DEADLINE, name, "status") for name in names], ["Done", "Open", "Done"]
        )
        doc.update({"paid_on": nowdate(), "cpr_no": " IT-1 "})
        doc.save()
        paid = frappe.db.get_value(DEADLINE, names[1], ["status", "reference_no", "amount"])
        self.assertEqual(paid, ("Done", "IT-1", 36))

    def test_revised_return(self):
        self.invoice(submit=True)
        doc = self.make(submit=True)
        doc.update({"filed_on": nowdate(), "paid_on": nowdate()})
        doc.save()
        doc.cancel()
        self.invoice(submit=True)
        revised = self.make()
        self.assertEqual(revised.name, f"{doc.name}-1")
        self.assertEqual((revised.already_paid, revised.balance_payable), (36, 36))
        self.assertFalse(revised.filed_on)
        self.assertIn("Revised", revised.get_heading())


class TestBooking(ReturnTestCase):
    def can_book(self, doc):
        doc = frappe.get_doc(doc.doctype, doc.name)
        doc.run_method("onload")
        return doc.get_onload("can_book")

    def test_journal_entry(self):
        payable = self.account_of("Sales Tax Payable", "GST 18%")
        self.invoice(taxes=(("GST 18%", 18), ("Further Tax 4%", 4)), submit=True)
        self.purchase(self.supplier, rate=100)
        doc = self.make(payable_account=payable)
        with self.assertRaisesRegex(frappe.ValidationError, "Submit"):
            fbr_return.make_journal_entry(doc.name)
        self.assertFalse(self.can_book(doc))
        doc.submit()
        self.assertTrue(self.can_book(doc))
        entry = fbr_return.make_journal_entry(doc.name)
        booked = {
            row.account: flt(row.debit_in_account_currency - row.credit_in_account_currency)
            for row in entry.accounts
        }
        # 36 output tax less 18 input tax on the same account, and 8 further tax.
        self.assertEqual(
            booked, {self.account("GST 18%"): 18, self.account("Further Tax 4%"): 8, payable: -26}
        )
        entry.insert().submit()
        self.assertFalse(self.can_book(doc))
        with self.assertRaisesRegex(frappe.ValidationError, "booked already"):
            fbr_return.make_journal_entry(doc.name)
        # The entry is no tax of this month.
        self.assertFalse(doc.is_outdated())
        with self.assertRaisesRegex(frappe.ValidationError, "Journal Entry first"):
            doc.cancel()
        entry.cancel()
        doc.reload()
        doc.cancel()
        again = self.make()
        self.assertEqual(again.balance_payable, 26)
        self.assertNotIn("Other documents", again.to_check or "")

    def test_without_an_account_the_rest_is_left_open(self):
        self.invoice(submit=True)
        doc = self.make(submit=True)
        rows = fbr_return.make_journal_entry(doc.name).accounts
        self.assertEqual([(row.account, row.credit_in_account_currency) for row in rows][-1], (None, 36))

    def test_credit_that_is_carried_forward_is_not_booked(self):
        self.purchase(self.supplier, rate=100)
        doc = self.make(submit=True)
        self.assertEqual((doc.balance_payable, doc.credit_carried_forward), (0, 18))
        self.assertFalse(self.can_book(doc))
        with self.assertRaisesRegex(frappe.ValidationError, "nothing to book"):
            fbr_return.make_journal_entry(doc.name)

    def test_who_may_use_it(self):
        self.invoice(submit=True)
        doc = self.make(submit=True)
        with self.set_user(self.user("Sales User")), self.assertRaises(frappe.PermissionError):
            fbr_return.make_journal_entry(doc.name)
        # Sums are about the whole Company, also for those who may see a part of the customers only.
        other = self._party("Customer", "_FBR Return Other")
        accountant = self.user("Accounts User")
        frappe.get_doc(doctype="User Permission", user=accountant, allow="Customer", for_value=other).insert()
        doc.cancel()
        with self.set_user(accountant):
            again = self.make()
            self.assertEqual(again.output_tax, 36)
            with self.assertRaises(frappe.PermissionError):
                again.submit()


class TestReturnOfALiveCompany(LiveTestCase, ReturnTestCase):
    def test_open_points(self):
        self.invoice(submit=True)
        doc = self.make()
        self.assertIn("Sales that FBR does not have: 1", doc.to_check)
        self.assertIn("Purchases not compared with FBR's list yet", doc.to_check)

    def test_dashboard_knows_the_return(self):
        def get_check():
            return get_return_checks(self.company.name)["checks"][-1]

        last_month = add_months(get_first_day(nowdate()), -1)
        self.assertEqual((get_check()["state"], get_check()["route"][2]), ("missing", "new"))
        doc = self.make(from_date=last_month)
        self.assertIn("draft", get_check()["text"])
        doc.submit()
        self.assertIn("not filed yet", get_check()["text"])
        doc.filed_on = nowdate()
        doc.save()
        self.assertEqual(get_check()["state"], "done")
        with self.set_user(self.user("Sales User")):
            routes = [check["route"][1] for check in get_return_checks(self.company.name)["checks"]]
        self.assertNotIn(RETURN, routes)


class TestAnnexes(ReturnTestCase):
    def run_report(self, report, annex):
        filters = {
            "company": self.company.name,
            "from_date": nowdate(),
            "to_date": nowdate(),
            "layout": annex,
        }
        columns, rows = report.execute(filters)[:2]
        names = [name for name, _fieldtype in COLUMNS[annex]]
        self.assertEqual([column["label"].partition(". ")[2] for column in columns], names)
        fields = [column["fieldname"] for column in columns]
        return [dict(zip(names, [row[field] for field in fields], strict=True)) for row in rows]

    def test_number_of_columns(self):
        # SRO 2271(I)/2026
        self.assertEqual((len(COLUMNS[ANNEX_A]), len(COLUMNS[ANNEX_C])), (38, 34))

    def test_sales(self):
        sold = self.invoice(taxes=(("GST 18%", 18), ("Further Tax 4%", 4)), submit=True)
        self.export()
        (row,) = self.run_report(fbr_sales_tax_report, ANNEX_C)
        expected = {
            "Sr. No.": "1",
            "Buyer Registration No": "7654321",
            "Supplier Registration No.": "1234567",
            "Sale Origination Province": "PUNJAB",
            "Destination Province": "SINDH",
            "Invoice Type": "Sale Invoice",
            "Invoice No.": sold.name,
            "HS Code": "0101.2100",
            "Rate": "18%",
            "Value of Sales Excl. ST": 200,
            "Sales Tax/FED in ST Mode": 36,
            "Further Tax": 8,
            "Status": None,
        }
        self.assertEqual({key: row[key] for key in expected}, expected)

    def test_purchases(self):
        bought = self.purchase(self.supplier)
        frappe.db.set_value("Purchase Invoice", bought.name, "custom_fbr_match", "Cancelled at FBR")
        self.purchase(self._party("Supplier", "_FBR Annex Abroad", country="China"))
        (row,) = self.run_report(fbr_input_tax_report, ANNEX_A)
        expected = {
            "Supplier Registration No.": "1112223",
            "Supplier Type": "Registered",
            "Buyer Registration No.": "1234567",
            "Document Number": bought.bill_no,
            "Rate": "18%",
            "Values of Purchases Excl. Sales Tax": 1000,
            "Sales Tax/FED in ST Mode": 180,
            "InAdmissible Creditable inputs": "Yes",
            "Input Credit not Allowed": 180,
            "Sales Tax Claimed in": getdate().strftime("%B %Y"),
        }
        self.assertEqual({key: row[key] for key in expected}, expected)
        self.assertIn("cancelled", row["Reason for Non Creditable Input"])
