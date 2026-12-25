"""Income tax withheld from suppliers: the rate, the statement, the deposits and the certificates."""

from random import randint

import frappe
from frappe.utils import add_days, flt, getdate, nowdate, random_string

from fbr_e_invoicing import pakistan_tax_setup as setup
from fbr_e_invoicing.api import fbr_withholding as withholding
from fbr_e_invoicing.api.fbr_documents import get_payment_data
from fbr_e_invoicing.api.fbr_tax import NOT_REPORTED, classify_tax_account
from fbr_e_invoicing.api.fbr_taxpayer import (
    FILER,
    FILER_FIELD,
    LIKELY_NON_FILER,
    NON_FILER,
    get_advice,
)
from fbr_e_invoicing.api.fbr_test_case import FBRTestCase
from fbr_e_invoicing.fbr_e_invoicing.report.fbr_withholding_statement.fbr_withholding_statement import execute
from fbr_e_invoicing.utils import read_data

GOODS, SERVICES = "WHT 153(1)(a) Goods", "WHT 153(1)(b) Services"
RETAILERS, RENT = "WHT 236H Retailers", "WHT 155 Rent to Companies"


class WithholdingTestCase(FBRTestCase):
    def setUp(self):
        super().setUp()
        frappe.local.message_log = []
        self.supplier = self.new_supplier()

    def new_supplier(self, category=GOODS, **values):
        values = {
            "tax_id": str(randint(1000000, 9999999)),
            FILER_FIELD: FILER,
            "tax_withholding_category": category,
            **values,
        }
        return self._party("Supplier", f"_FBR Seller {random_string(6)}", **values)

    def buy(self, value, supplier=None, **values):
        return self.purchase(supplier or self.supplier, rate=value, apply_tds=1, **values)

    def get_withheld(self, doc):
        rows = [tax for tax in doc.taxes if tax.is_tax_withholding_account]
        self.assertTrue(all(tax.add_deduct_tax == "Deduct" for tax in rows))
        return sum(flt(tax.tax_amount) for tax in rows)

    def get_messages(self):
        return " ".join(str(message.get("message")) for message in frappe.get_message_log())

    def deposit(self, amount, section="153(1)(a)", **values):
        return frappe.get_doc(
            {
                "doctype": "FBR Tax Deposit",
                "company": self.company.name,
                "section": section,
                "from_date": nowdate(),
                "to_date": nowdate(),
                "cpr_no": f"IT-{random_string(8)}",
                "deposited_on": nowdate(),
                "amount": amount,
                "bank": "State Bank of Pakistan",
                "branch": "Lahore",
                **values,
            }
        ).insert()

    def certificate(self, **values):
        return frappe.get_doc(
            {
                "doctype": "FBR Withholding Certificate",
                "company": self.company.name,
                "party_type": "Supplier",
                "party": self.supplier,
                "section": "153(1)(a)",
                "from_date": nowdate(),
                "to_date": nowdate(),
                **values,
            }
        )


class TestRates(WithholdingTestCase):
    def test_every_kind_of_payment_has_its_rates(self):
        rows = read_data("withholding_categories")
        self.assertGreater(len(rows), 15)
        for row in rows:
            doc = frappe.get_doc(setup.WITHHOLDING_CATEGORY, row["name"])
            self.assertEqual(doc.custom_fbr_section, row["section"])
            account = next(entry.account for entry in doc.accounts if entry.company == self.company.name)
            self.assertEqual(frappe.db.get_value("Account", account, "root_type"), "Liability")
            # FBR's interface for invoices has nothing to do with income tax.
            self.assertEqual(classify_tax_account(account), NOT_REPORTED)
            groups = {rate.tax_withholding_group for rate in doc.rates}
            self.assertTrue(groups <= set(withholding.GROUPS))
            for filer, non_filer in row["rates"].values():
                self.assertLess(filer, non_filer)

    def test_tax_on_the_amount_with_sales_tax(self):
        doc = self.buy(100000)
        self.assertEqual(doc.tax_withholding_group, "Company")
        self.assertEqual((self.get_withheld(doc), doc.grand_total), (5900, 112100))

    def test_type_and_filer_status_decide(self):
        for values, group, tax in (
            ({"supplier_type": "Individual"}, "Individual or AOP", 6490),
            ({"supplier_type": "Partnership"}, "Individual or AOP", 6490),
            ({FILER_FIELD: NON_FILER}, "Company, Non-Filer", 11800),
            ({"supplier_type": "Individual", FILER_FIELD: NON_FILER}, "Individual or AOP, Non-Filer", 12980),
        ):
            with self.subTest(group=group):
                supplier = self.new_supplier(**values)
                self.assertEqual(frappe.db.get_value("Supplier", supplier, "tax_withholding_group"), group)
                doc = self.buy(100000, supplier, submit=False)
                self.assertEqual((doc.tax_withholding_group, self.get_withheld(doc)), (group, tax))

    def test_group_follows_the_status(self):
        doc = frappe.get_doc("Supplier", self.supplier)
        doc.set(FILER_FIELD, NON_FILER)
        doc.save()
        self.assertEqual(doc.tax_withholding_group, "Company, Non-Filer")
        doc.set(FILER_FIELD, FILER)
        doc.save()
        self.assertEqual(doc.tax_withholding_group, "Company")

    def test_advice_says_which_rate_is_used(self):
        for status, text in ((NON_FILER, "at the rate for non-filers"), (LIKELY_NON_FILER, "rate of filers")):
            values = {"tax_id": "2345678", FILER_FIELD: status, "tax_withholding_category": GOODS}
            self.assertIn(text, " ".join(get_advice("Supplier", values)))

    def test_nothing_below_the_limit(self):
        first = self.buy(50000)
        self.assertEqual(self.get_withheld(first), 0)
        # Then on everything of this year.
        second = self.buy(20000)
        self.assertEqual(self.get_withheld(second), flt((59000 + 23600) * 0.05))
        rows = withholding.get_entries(self.company.name, nowdate(), nowdate())
        self.assertEqual({row.taxable_name for row in rows}, {first.name, second.name})
        self.assertEqual({row.withholding_name for row in rows}, {second.name})
        self.assertEqual(sum(row.withholding_amount for row in rows), 4130)

    def test_person_who_was_entered_as_a_company(self):
        """ERPNext takes every new supplier for a Company."""
        person = {"tax_id": "35201-1234567-1", "custom_cnic": None}
        name = self.new_supplier(**person)
        self.assertIn("probably a person", self.get_messages())
        frappe.clear_messages()
        doc = frappe.get_doc("Supplier", name)
        doc.save()
        self.assertEqual(self.get_messages(), "")
        self.new_supplier(supplier_type="Individual", **person)
        self.new_supplier()
        self.assertNotIn("probably a person", self.get_messages())
        self.buy(100000, name)
        [entry] = withholding.get_entries(self.company.name, nowdate(), nowdate())
        party = frappe._dict(frappe.get_doc("Supplier", name).as_dict())
        self.assertTrue(withholding.is_person_as_company("Supplier", party))
        rows = execute({"company": self.company.name, "from_date": nowdate(), "to_date": nowdate()})[1]
        self.assertEqual([row.withholding_name for row in rows], [entry.withholding_name])
        self.assertIn("Supplier Type is Company", rows[0].what_to_check)

    def test_category_of_the_item(self):
        self.addCleanup(frappe.clear_document_cache, "Item", self.item)
        frappe.db.set_value("Item", self.item, "purchase_tax_withholding_category", SERVICES)
        frappe.clear_document_cache("Item", self.item)
        supplier = self.new_supplier(category=None, supplier_type="Individual")
        doc = self.buy(100000, supplier, submit=False)
        self.assertEqual(doc.tax_withholding_group, "Individual or AOP")
        self.assertEqual(self.get_withheld(doc), 16520)

    def test_no_rate_for_this_supplier(self):
        """The rent of individuals has slabs, which a category cannot have."""
        supplier = self.new_supplier(category=RENT, supplier_type="Individual")
        self.assertRaisesRegex(frappe.ValidationError, "has no rate for", self.buy, 100000, supplier)

    def test_former_categories_find_their_group(self):
        name = "Withholding Tax - 5% (Purchases)"
        if not frappe.db.exists(setup.WITHHOLDING_CATEGORY, name):
            frappe.get_doc(doctype="Tax Withholding Group", group_name=name).insert()
            doc = frappe.copy_doc(frappe.get_doc(setup.WITHHOLDING_CATEGORY, GOODS))
            doc.update({"name": name, "custom_fbr_section": None, "tax_deduction_basis": "Net Total"})
            doc.rates = doc.rates[:1]
            doc.rates[0].tax_withholding_group = name
            doc.insert()
        supplier = self.new_supplier(category=name)
        self.assertEqual(frappe.db.get_value("Supplier", supplier, "tax_withholding_group"), name)

    def test_what_somebody_has_chosen_stays(self):
        group = frappe.get_doc(doctype="Tax Withholding Group", group_name=random_string(8)).insert().name
        category = frappe.get_doc(setup.WITHHOLDING_CATEGORY, GOODS)
        category.append("rates", {**self.get_rate(category), "tax_withholding_group": group})
        category.rates[-1].tax_withholding_rate = 1
        self.addCleanup(frappe.clear_document_cache, category.doctype, category.name)
        category.save()
        supplier = self.new_supplier(tax_withholding_group=group)
        self.assertEqual(frappe.db.get_value("Supplier", supplier, "tax_withholding_group"), group)
        self.assertEqual(self.get_withheld(self.buy(100000, supplier, submit=False)), 1180)

    def get_rate(self, category):
        """The period that it is now. A site can have rates for other tax years as well."""
        row = next(row for row in category.rates if row.from_date <= getdate() <= row.to_date)
        return {"from_date": row.from_date, "to_date": row.to_date}

    def test_status_that_nobody_knows(self):
        self.buy(100000, submit=False)
        self.assertNotIn("filer", self.get_messages())
        self.buy(100000, self.new_supplier(**{FILER_FIELD: None}), submit=False)
        self.assertIn("not known whether", self.get_messages())
        frappe.local.message_log = []
        doc = self.buy(100000, submit=False)
        frappe.db.set_value("Supplier", self.supplier, FILER_FIELD, NON_FILER)
        doc.save()
        self.assertIn("belongs to", self.get_messages())

    def test_collected_from_customers(self):
        customer = self._party(
            "Customer",
            f"_FBR Retailer {random_string(6)}",
            customer_type="Individual",
            tax_withholding_category=RETAILERS,
            **{FILER_FIELD: NON_FILER},
        )
        self._address("Customer", customer)
        doc = self.invoice(customer=customer, apply_tds=1)
        self.assertEqual(doc.tax_withholding_group, "Individual or AOP, Non-Filer")
        # 2.5% of 236, in whole rupees.
        self.assertEqual(doc.grand_total, 242)

    def test_withheld_by_a_customer_is_something_else(self):
        category = frappe.copy_doc(frappe.get_doc(setup.WITHHOLDING_CATEGORY, GOODS))
        category.name = random_string(8)
        category.accounts = category.accounts[:1]
        category.accounts[0].update(
            {"company": self.company.name, "account": self.account("Income Tax Withheld by Customers")}
        )
        category.insert()
        customer = frappe.get_doc("Customer", self.customer)
        customer.tax_withholding_category = category.name
        customer.save()
        self.assertIn("adds tax to the invoices", self.get_messages())

    def test_advance_to_a_supplier(self):
        company = frappe.get_doc("Company", self.company.name)
        doc = frappe.get_doc(
            doctype="Payment Entry",
            payment_type="Pay",
            company=company.name,
            posting_date=nowdate(),
            party_type="Supplier",
            party=self.supplier,
            paid_from=self.account("Cash"),
            paid_to=company.default_payable_account,
            paid_amount=100000,
            received_amount=100000,
            source_exchange_rate=1,
            target_exchange_rate=1,
            apply_tds=1,
            tax_withholding_category=GOODS,
        ).insert()
        self.assertEqual(doc.tax_withholding_group, "Company")
        doc.submit()
        # The voucher shows what the bank has paid.
        data = get_payment_data(doc)
        self.assertEqual((data.paid, data.settled), (95000, 100000))
        self.assertEqual(data.deductions, [("Income Tax Withheld 153(1)(a)", 5000)])
        (row,) = withholding.get_entries(self.company.name, nowdate(), nowdate())
        self.assertEqual((row.withholding_name, row.withholding_amount), (doc.name, 5000))


class TestStatement(WithholdingTestCase):
    def test_dates(self):
        for date, due in (
            # A Monday, and the Sunday at the end of its week.
            ("2026-12-21", "2027-01-03"),
            ("2026-12-27", "2027-01-03"),
            ("2026-12-28", "2027-01-10"),
        ):
            self.assertEqual(getdate(withholding.get_due_date(date)), getdate(due), date)
        for date, due in (
            ("2026-09-30", "2026-10-20"),
            ("2026-12-31", "2027-01-20"),
            ("2027-03-31", "2027-04-20"),
            ("2027-06-01", "2027-07-20"),
        ):
            self.assertEqual(withholding.get_statement_date(date), getdate(due), date)

    def run_report(self, **filters):
        filters = {"company": self.company.name, "from_date": nowdate(), "to_date": nowdate(), **filters}
        columns, rows, message, _chart, summary = execute(filters)
        self.assertIn("due on", message)
        for row in rows:
            self.assertFalse({column["fieldname"] for column in columns} - set(row))
        return rows, [entry["value"] for entry in summary]

    def test_report(self):
        doc = self.buy(100000)
        nobody = self.new_supplier(tax_id=None, category=SERVICES)
        self.buy(100000, nobody)
        rows, summary = self.run_report()
        first = rows[0]
        self.assertEqual(
            (first.withholding_name, first.section, first.tax_rate, first.withholding_amount),
            (doc.name, "153(1)(a)", 5, 5900),
        )
        self.assertEqual(summary, [22420, 22420, 1])
        rows, _summary = self.run_report(only_to_check=1)
        self.assertEqual([row.party for row in rows], [nobody])
        self.assertIn("NTN or CNIC", rows[0].what_to_check)
        rows, _summary = self.run_report(section="153(1)(a)")
        self.assertEqual([row.party for row in rows], [self.supplier])

        deposit = self.deposit(5900)
        rows, summary = self.run_report()
        self.assertEqual([row.cpr_no for row in rows], [deposit.cpr_no, ""])
        self.assertEqual(summary[1], 16520)

    def test_what_is_late(self):
        self.buy(100000, posting_date=add_days(nowdate(), -20))
        rows, _summary = self.run_report(from_date=add_days(nowdate(), -20))
        self.assertIn("It was due on", rows[0].what_to_check)

    def test_non_filer_with_the_rate_of_filers(self):
        self.buy(100000)
        frappe.db.set_value("Supplier", self.supplier, FILER_FIELD, NON_FILER)
        self.assertIn("non-filers is 10%", self.run_report()[0][0].what_to_check)

    def test_cancelled_invoices_do_not_count(self):
        self.buy(100000).cancel()
        self.assertEqual(self.run_report()[0], [])

    def test_other_companies_are_not_shown(self):
        user = self.user("Accounts User")
        frappe.permissions.add_user_permission("Company", "_FBR First Company", user, ignore_permissions=True)
        with self.set_user(user):
            self.assertRaises(frappe.PermissionError, self.run_report)


class TestDepositsAndCertificates(WithholdingTestCase):
    def test_deposit_is_compared(self):
        self.buy(100000)
        doc = self.deposit(5000)
        self.assertEqual((doc.withheld_amount, doc.difference), (5900, 900))
        self.assertIn("was deposited", self.get_messages())

    def test_one_deposit_for_each_period(self):
        self.deposit(100)
        self.assertRaisesRegex(frappe.ValidationError, "already about a part", self.deposit, 100)
        self.deposit(100, section="153(1)(b)")

    def test_deposit_that_was_not_enough(self):
        first, second = self.buy(100000), self.buy(50000)
        short = self.deposit(6000)
        doc = self.certificate().insert()
        self.assertEqual(doc.not_deposited, 2850)
        rows = execute(self.report_filters())[1]
        problems = {row.taxable_name or row.document: row.what_to_check for row in rows}
        self.assertFalse(problems[first.name])
        self.assertIn("2,850.00", problems[second.name])

        # The rest, with a challan of its own.
        rest = self.deposit(2850)
        self.assertEqual((rest.withheld_amount, rest.difference), (2850, 0))
        doc.save()
        self.assertEqual(doc.not_deposited, 0)
        self.assertEqual({row.deposit for row in doc.deposits}, {short.name, rest.name})
        self.assertFalse([row for row in execute(self.report_filters())[1] if row.what_to_check])

    def report_filters(self):
        return frappe._dict(company=self.company.name, from_date=nowdate(), to_date=nowdate())

    def test_certificates_that_lack_something(self):
        self.buy(100000)
        period = {"company": self.company.name, "from_date": nowdate(), "to_date": nowdate()}
        [name] = withholding.create_certificates(**period)["created"]
        late = self.buy(50000)
        result = withholding.create_certificates(**period)
        self.assertEqual(result["created"], [])
        [changed] = result["changed"]
        self.assertEqual((changed["name"], changed["documents"]), (name, [late.name]))

    def test_deposit_for_a_single_supplier(self):
        other = self.new_supplier()
        self.buy(100000)
        self.buy(200000, other)
        everybody = self.deposit(5900)
        alone = self.deposit(11800, party_type="Supplier", party=other)
        everybody.save()
        self.assertEqual((everybody.withheld_amount, alone.withheld_amount), (5900, 11800))
        doc = self.certificate(party=other).insert()
        self.assertEqual([row.deposit for row in doc.deposits], [alone.name])

    def test_what_the_next_deposit_is_about(self):
        def find(**values):
            period = {"from_date": add_days(nowdate(), -9), "to_date": nowdate()}
            return withholding.get_open_deposit(self.company.name, **{**period, **values})

        self.assertIsNone(find())
        days = [getdate(add_days(nowdate(), days)) for days in (-8, -6, -4, -2)]
        for day in days:
            self.buy(100000, set_posting_time=1, posting_date=day, bill_date=day)
        self.buy(100000, self.new_supplier(category=SERVICES))
        self.assertEqual(
            find(), {"section": "153(1)(a)", "from_date": days[0], "to_date": days[3], "amount": 4 * 5900}
        )
        # What comes after another deposit needs one of its own.
        self.deposit(5900, from_date=days[2], to_date=days[2])
        self.assertEqual((find().to_date, find().amount), (days[1], 2 * 5900))
        self.deposit(11800, from_date=days[0], to_date=days[1])
        self.assertEqual((find().from_date, find().amount), (days[3], 5900))
        self.assertEqual(find(section="153(1)(b)").amount, 16520)
        with self.set_user(self.user("Sales User")):
            self.assertRaises(frappe.PermissionError, find)

    def test_dates_of_a_deposit(self):
        for values, text in (
            ({"to_date": add_days(nowdate(), -1)}, "cannot be before"),
            ({"deposited_on": add_days(nowdate(), 1)}, "in the future"),
            ({"deposited_on": add_days(nowdate(), -1)}, "before it was withheld"),
            ({"amount": 0}, "Enter the amount"),
        ):
            with self.subTest(text=text):
                self.assertRaisesRegex(frappe.ValidationError, text, self.deposit, **{"amount": 1, **values})

    def test_certificate(self):
        self._address("Supplier", self.supplier)
        first, second = self.buy(100000), self.buy(50000)
        doc = self.certificate().insert()
        self.assertEqual((doc.taxable_amount, doc.tax, doc.not_deposited), (177000, 8850, 8850))
        self.assertEqual([row.document for row in doc.details], [first.name, second.name])
        self.assertIn("1 Main Road", doc.address)
        self.assertRaisesRegex(frappe.ValidationError, "was deposited", doc.submit)

        deposit = self.deposit(8850)
        doc.reload()
        doc.update({"signed_by": "Ayesha Example", "designation": "Accountant"})
        doc.submit()
        self.assertEqual((doc.not_deposited, doc.deposits[0].cpr_no), (0, deposit.cpr_no))
        html = frappe.get_print(doc.doctype, doc.name, print_format="FBR Withholding Certificate")
        for text in ("See rule 42", "8,850.00", "177,000.00", deposit.cpr_no, "Original", "Ayesha Example"):
            self.assertIn(text, html)
        doc.is_duplicate = 1
        doc.save()
        html = frappe.get_print(doc.doctype, doc.name, print_format="FBR Withholding Certificate")
        self.assertIn("Duplicate", html)
        self.assertNotIn("Original", html)

        # Nobody gets two about the same tax, and the documents stay as they are certified.
        self.assertRaisesRegex(frappe.ValidationError, "already about a part", self.certificate().insert)
        self.assertRaises(frappe.LinkExistsError, first.cancel)
        doc.cancel()
        again = self.certificate().insert()
        self.assertEqual(again.signed_by, "Ayesha Example")

    def test_certificate_that_is_still_right(self):
        """An advance is listed as the payment. Once it is settled, its tax belongs to the invoice."""
        first = self.buy(100000)
        self.deposit(5900)
        doc = self.certificate().insert()
        doc.submit()
        period = (self.company.name, nowdate(), nowdate())
        self.assertEqual(withholding.get_open_certificates(*period), ([], []))
        frappe.db.set_value(
            "FBR Withholding Certificate Detail", {"parent": doc.name}, "document", "ACC-PAY-00001"
        )
        self.assertEqual(withholding.get_open_certificates(*period), ([], []))
        # Another sum: something is missing.
        second = self.buy(50000)
        _wanted, changed = withholding.get_open_certificates(*period)
        self.assertIn(second.name, frappe.as_json(changed))
        self.assertIn(first.name, frappe.as_json(changed))

    def test_nothing_to_certify(self):
        self.assertRaisesRegex(frappe.ValidationError, "Nothing was withheld", self.certificate().insert)

    def test_certificates_for_everybody(self):
        other = self.new_supplier(category=SERVICES)
        self.buy(100000)
        self.buy(100000, other)
        period = {"company": self.company.name, "from_date": nowdate(), "to_date": nowdate()}
        result = withholding.create_certificates(**period, section="153(1)(b)")
        self.assertEqual((len(result["created"]), result["left"]), (1, 0))
        withholding.create_certificates(**period)
        rows = frappe.get_all(
            "FBR Withholding Certificate", {"company": self.company.name}, ["party", "section", "tax"]
        )
        self.assertEqual(
            {(row.party, row.section, row.tax) for row in rows},
            {(self.supplier, "153(1)(a)", 5900), (other, "153(1)(b)", 16520)},
        )
        self.assertEqual(withholding.create_certificates(**period)["created"], [])
        with self.set_user(self.user("Employee")):
            self.assertRaises(frappe.PermissionError, withholding.create_certificates, **period)


class TestWithheldByCustomers(WithholdingTestCase):
    def test_accounts(self):
        accounts = withholding.get_accounts_for_withheld_tax(self.company.name)
        self.assertEqual(accounts["income_tax"], self.account("Income Tax Withheld by Customers"))
        self.assertEqual(accounts["sales_tax"], self.account("Sales Tax Withheld by Customers"))
        self.assertTrue(accounts["cost_center"])
        with self.set_user(self.user("Employee")):
            self.assertRaises(
                frappe.PermissionError, withholding.get_accounts_for_withheld_tax, self.company.name
            )
