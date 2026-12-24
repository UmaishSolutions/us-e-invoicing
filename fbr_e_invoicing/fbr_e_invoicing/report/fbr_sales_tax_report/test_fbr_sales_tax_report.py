# Copyright (c) 2027, Umaish Solutions and contributors
# For license information, please see license.txt

import frappe
from erpnext.controllers.sales_and_purchase_return import make_return_doc
from frappe.desk.query_report import run
from frappe.utils import add_days, nowdate, random_string

from fbr_e_invoicing.api.fbr_test_case import FBRTestCase, fbr_answer


class TestFBRSalesTaxReport(FBRTestCase):
    def report(self, **filters):
        result = run(
            "FBR Sales Tax Report",
            {"company": self.company.name, "from_date": nowdate(), "to_date": nowdate(), **filters},
        )
        return [frappe._dict(row) for row in result["result"] if isinstance(row, dict)], result

    def test_one_line_per_item_with_what_was_charged(self):
        doc = self.invoice(
            submit=True,
            items=[
                {"item_code": self.item, "qty": 2, "rate": 100, "item_tax_template": self.template()},
                {"item_code": self.item, "qty": 1, "rate": 50, "item_tax_template": self.template()},
            ],
            taxes=(("GST 18%", 18), ("Further Tax 4%", 4), ("Federal Excise Duty (FED)", 5)),
        )
        self.process(doc, fbr_answer())
        rows, result = self.report()
        self.assertEqual([row.name for row in rows], [doc.name, doc.name])
        row = rows[0]
        self.assertEqual(
            (row.value, row.sales_tax, row.further_tax, row.fed, row.extra_tax, row.total, row.rate),
            (200, 36, 8, 10, 0, 254, 18),
        )
        self.assertEqual(
            (
                row.province,
                row.buyer_tax_id,
                row.registration,
                row.hs_code,
                row.fbr_status,
                row.fbr_invoice_number,
            ),
            ("SINDH", "7654321", "Registered", "0101.2100", "Valid", "7654321DI1"),
        )
        self.assertTrue(result["add_total_row"])
        summary = {card["label"]: card["value"] for card in result["report_summary"]}
        self.assertEqual(
            (summary["Value Excl. Sales Tax"], summary["Sales Tax"], summary["Invoices Not at FBR"]),
            (250, 45, 0),
        )

    def test_returns_and_other_currencies(self):
        receivable = frappe.get_doc(
            doctype="Account",
            company=self.company.name,
            account_name=f"_FBR USD {random_string(5)}",
            parent_account=self.account("Accounts Receivable"),
            account_type="Receivable",
            account_currency="USD",
        ).insert()
        doc = self.invoice(submit=True, currency="USD", conversion_rate=280, debit_to=receivable.name)
        note = make_return_doc(doc.doctype, doc.name)
        note.items[0].qty = -1
        note.insert().submit()
        amounts = {row.name: (row.value, row.sales_tax, row.total) for row in self.report()[0]}
        self.assertEqual(amounts, {doc.name: (56000, 10080, 66080), note.name: (-28000, -5040, -33040)})

    def test_discount_as_a_line_of_its_own(self):
        """It lowers the tax as well as the value."""
        frappe.db.set_single_value("Selling Settings", "allow_negative_rates_for_items", 1)
        template = self.template()
        self.invoice(
            submit=True,
            custom_submit_to_fbr=0,
            items=[
                {"item_code": self.item, "qty": 3, "rate": 100, "item_tax_template": template},
                {"item_code": self.item, "qty": 1, "rate": -100, "item_tax_template": template},
            ],
        )
        rows = [(row.value, row.sales_tax, row.total) for row in self.report()[0]]
        self.assertEqual(rows, [(300, 54, 354), (-100, -18, -118)])

    def test_what_the_tax_of_3rd_schedule_goods_is_charged_on(self):
        soap = self._item(f"_FBR Soap {random_string(5)}", "3rd Schedule Goods", custom_fbr_retail_price=100)
        doc = self.invoice(
            submit=True,
            custom_submit_to_fbr=0,
            items=[
                {"item_code": soap, "qty": 2, "rate": 960, "uom": "Box", "conversion_factor": 12},
                {"item_code": self.item, "qty": 1, "rate": 100},
            ],
        )
        make_return_doc(doc.doctype, doc.name).insert().submit()
        amounts = [(row.value, row.retail_value) for row in self.report()[0]]
        self.assertCountEqual(amounts, [(1920, 2400), (100, 0), (-1920, -2400), (-100, 0)])

    def test_filters(self):
        sindh = self.invoice(submit=True)
        punjab = self.invoice(submit=True, custom_fbr_buyer_province="PUNJAB")
        self.process(punjab, fbr_answer())
        draft = self.invoice()
        old = self.invoice(submit=True)
        old.db_set("posting_date", add_days(nowdate(), -1))
        for filters, wanted in (
            ({}, {sindh, punjab}),
            ({"province": "PUNJAB"}, {punjab}),
            ({"province": "BALOCHISTAN"}, set()),
            ({"fbr_status": "Not Posted"}, {sindh}),
            ({"report_status": "Draft"}, {draft}),
            ({"customer": self.customer, "from_date": old.posting_date}, {sindh, punjab, old}),
        ):
            names = {row.name for row in self.report(**filters)[0]}
            self.assertEqual(names, {doc.name for doc in wanted}, filters)

    def test_only_for_those_who_may_see_the_company(self):
        user = self.user("Accounts User")
        self.invoice(submit=True)
        with self.set_user(user):
            self.assertEqual(len(self.report()[0]), 1)
        other = frappe.db.get_value("Company", {"name": ["!=", self.company.name]})
        frappe.get_doc(doctype="User Permission", user=user, allow="Company", for_value=other).insert()
        with self.set_user(user):
            self.assertRaises(frappe.PermissionError, self.report)

    def test_sales_tax_on_services_is_apart(self):
        province = "Standard Sales Service Tax Punjab 16%"
        goods, service = self.invoice(submit=True), self.service(province)
        rows, result = self.report()
        by_name = {row.name: row for row in rows}
        self.assertEqual((by_name[goods.name].sales_tax, by_name[goods.name].service_tax), (36, 0))
        row = by_name[service.name]
        self.assertEqual((row.sales_tax, row.service_tax, row.rate, row.total), (0, 32, 16, 232))
        self.assertIn("Sales Tax on Services", [card["label"] for card in result["report_summary"]])
        for wanted, name in (("Goods", goods.name), ("Services", service.name)):
            rows, result = self.report(sales_tax_on=wanted)
            self.assertEqual([row.name for row in rows if row.name], [name])
        # Most Companies sell none.
        labels = [card["label"] for card in self.report(sales_tax_on="Goods")[1]["report_summary"]]
        self.assertNotIn("Sales Tax on Services", labels)

    def service(self, account):
        item = {"item_code": self.item, "qty": 2, "rate": 100}
        return self.invoice(items=[item], taxes=((account, 16),), submit=True, custom_submit_to_fbr=0)
