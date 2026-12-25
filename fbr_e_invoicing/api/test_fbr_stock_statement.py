import frappe
from frappe.utils import add_days, add_months, flt, formatdate, get_first_day, getdate, nowdate

from fbr_e_invoicing.api import fbr_stock_statement
from fbr_e_invoicing.api.fbr_stock_statement import STATEMENT, guess_item_type
from fbr_e_invoicing.api.fbr_test_case import STANDARD
from fbr_e_invoicing.api.test_fbr_annexes import StockTestCase
from fbr_e_invoicing.api.test_fbr_customs import GOODS

GST = (("GST 18%", 18),)


class StatementTestCase(StockTestCase):
    def setUp(self):
        super().setUp()
        self.last_month = add_months(self.month, -1)

    def state(self, submit=False, **values):
        doc = frappe.get_doc(
            {"doctype": STATEMENT, "company": self.company.name, "from_date": nowdate(), **values}
        ).insert()
        return doc.submit() if submit else doc

    def row(self, doc, item, origin="Domestic"):
        [row] = [row for row in doc.items if row.item_code == item and row.origin == origin]
        return row

    def quantities(self, row):
        """Of what was there and came in: used for taxable, exempt and zero-rated supplies, and left"""
        return [
            flt(row.get(f"{stage}_qty"), 4)
            for stage in ("opening", "received", "taxable", "exempt", "zero_rated", "closing")
        ]

    def sell_abroad(self, item, qty):
        if not hasattr(self, "abroad_sale"):
            self.abroad_sale = self.export()
        buyer = {field: self.abroad_sale.get(field) for field in ("customer", "customer_address")}
        return self.sell(item, qty, **buyer)


class TestStockStatement(StatementTestCase):
    def test_goods_that_are_sold(self):
        item = self.goods("Traded")
        self.buy(item, 10, 100, taxes=GST)
        self.sell(item, 4)
        self.sell_abroad(item, 3)
        doc = self.state()
        self.assertEqual(doc.name, f"{self.company.abbr}-Stock-{getdate():%Y-%m}")
        [row] = doc.items
        self.assertEqual(self.quantities(row), [0, 10, 4, 0, 3, 3])
        self.assertEqual(
            (row.item_type, row.origin, row.sales_tax_rate), ("Same-state goods", "Domestic", 18)
        )
        self.assertEqual((row.received_value, row.taxable_value, row.closing_value), (1000, 400, 300))
        self.assertEqual(
            (doc.received_tax, doc.tax_on_taxable, doc.tax_on_exempt, doc.tax_on_zero_rated, doc.closing_tax),
            (180, 72, 0, 54, 54),
        )
        self.assertIn("The opening balance is an estimate", doc.to_check)

        [line], message = self.run_report("Annex-H")
        used = "Consumed/Sold during the month (Domestic Taxable Supplies)"
        expected = {
            "HS Code": "0101.2100",
            "Item Description": "Traded",
            "Unit of Measure": "Numbers, pieces, units",
            "Item Type": "Same-state goods",
            "Value of Input Goods: Purchased/Imported during the month": 1000,
            f"Quantity of Goods: {used}": 4,
            f"Input Tax Involved: {used}": 72,
            "Input Tax Involved: Consumed/Exported (Zero rated/Exports)": 54,
            "Input Tax Involved: Closing Balance": 54,
            "Sales Tax Rate": "18%",
        }
        self.check(line, **expected)
        self.assertRegex(message, rf"come from .*{doc.name}.*, a draft")
        lines = {line["Sr."]: line for line in self.run_report("Annex-F")[0]}
        self.assertEqual(len(lines), 12)
        self.check(lines["1b"], **{"Domestic Purchases": 1000, "Imports": 0, "Total": 1000})
        self.check(lines["2c"], **{"Domestic Purchases": 126, "Total": 126})
        self.check(lines["3d"], **{"Domestic Purchases": None, "Imports": 0, "Total": 0})
        self.assertEqual(lines["3b"]["Description"], "Value Addition Tax: Imported during the Period")

    def test_material_and_costs(self):
        """What is made of a material decides, and for what is in no product the value of all sales."""
        material = self.goods("Cotton")
        shirts, food = self.goods("Shirts"), self.goods("Food", "Exempt goods")
        self.buy(material, 10, 100, taxes=GST)
        self.purchase(self.supplier, rate=500)
        self.move("Repack", [(material, 6, 0), (shirts, 3, 200, True)])
        self.move("Repack", [(material, 2, 0), (food, 1, 200, True)])
        self.sell(shirts, 1)
        self.sell_abroad(shirts, 2)
        self.sell(food, 1)
        doc = self.state()
        self.assertEqual({row.item_code for row in doc.items}, {material, self.item})
        row = self.row(doc, material)
        self.assertEqual(self.quantities(row), [0, 10, 2, 2, 4, 2])
        self.assertEqual(row.item_type, "Direct raw material")
        # 500 in Pakistan, 500 exempt, and 1000 and 200 abroad
        shares = [flt(quantity, 2) for quantity in self.quantities(self.row(doc, self.item))]
        self.assertEqual(shares, [0, 1, 0.23, 0.23, 0.55, 0])
        self.assertEqual(flt(doc.tax_on_exempt, 2), flt(36 + 90 * 500 / 2200, 2))

    def test_months_follow_each_other(self):
        item = self.goods("Kept")
        self.buy(item, 10, 100, taxes=GST, posting_date=add_days(self.last_month, 1))
        self.sell(item, 4, posting_date=add_days(self.last_month, 2), set_posting_time=1)
        # The first statement works out from the purchases what is still there.
        first = self.state()
        self.assertEqual(self.quantities(first.items[0]), [6, 0, 0, 0, 0, 6])
        self.assertEqual((first.opening_tax, first.closing_tax), (108, 108))
        first.delete()

        before = self.state(from_date=self.last_month, submit=True)
        self.assertNotIn("not over yet", before.to_check)
        self.sell(item, 1)
        self.buy(item, 2, 200, taxes=GST)
        doc = self.state()
        self.assertEqual(self.quantities(doc.items[0]), [6, 2, 1, 0, 0, 7])
        self.assertNotIn("estimate", cstr_(doc.to_check))
        # At the average of 6 with a tax of 18 and 2 with one of 36
        self.assertEqual((doc.tax_on_taxable, doc.closing_tax), (22.5, 157.5))
        self.assertFalse(doc.is_outdated())
        self.buy(item, 1, 200)
        self.assertTrue(doc.is_outdated())
        with self.assertRaisesRegex(frappe.DuplicateEntryError, "for this month already"):
            self.state()

    def test_what_is_left_of_a_service(self):
        # Two months of insurance were paid, and one row is divided in two.
        self.purchase(self.supplier, posting_date=add_days(self.last_month, 1), taxes=GST)
        before = self.state(from_date=self.last_month)
        [row] = before.items
        quantity, value = row.received_qty, row.received_value
        row.taxable_qty = 0
        before.append("items", {**row.as_dict(), "name": None, "received_qty": 3, "received_value": 60})
        before.submit()
        # What came and went back is not in it.
        item = self.goods("Returned")
        bought = self.buy(item, 5, 100, taxes=GST)
        self.buy(item, -5, 100, taxes=GST, is_return=1, return_against=bought.name)
        doc = self.state()
        [row] = doc.items
        self.assertEqual(self.quantities(row), [quantity + 3, 0, quantity + 3, 0, 0, 0])
        self.assertEqual((row.opening_value, row.taxable_value), (value + 60, value + 60))

    def test_imports(self):
        """Value addition tax is not refunded: what is left of it goes to row 27."""
        item = self.goods("Bearings")
        self.declare(items=[{**GOODS, "item_code": item}, GOODS])
        self.buy(item, 10, 120, taxes=())
        self.move("Material Receipt", [(item, 10, 120)])
        self.sell(item, 5)
        doc = self.state()
        row = self.row(doc, item, "Imported")
        self.assertEqual((row.received_value, row.received_tax, row.received_vat), (1200, 216, 36))
        # 15 of 20 are left, and nobody knows which.
        self.assertEqual(self.quantities(row), [0, 10, 2.5, 0, 0, 7.5])
        self.assertEqual((doc.closing_vat, doc.received_tax), (27, 2 * 252))
        self.assertIn("which Item these are, so they count as used: Bearings", doc.to_check)

        result = self.make()
        self.assertIn(f"{doc.name} is still a draft", result.to_check)
        self.assertNotIn("27", self.rows(result))
        doc.submit()
        self.assertTrue(result.is_outdated())
        result.save()
        self.assertFalse(result.is_outdated())
        self.assertEqual((self.rows(result)["27"], self.rows(result)["28"]), (27, 2 * 252 - 27))
        # Nothing is left to carry forward once the output tax has taken all of it.
        self.invoice(items=[{"item_code": self.item, "qty": 100, "rate": 100}], submit=True)
        result.no_input_tax_limit = 1
        result.save()
        self.assertNotIn("27", self.rows(result))
        self.assertIn(
            "only Rs 0.00 of credit is left" if "Rs 0.00" in result.to_check else "of credit is left",
            result.to_check,
        )


class TestStatementInTheReturn(StatementTestCase):
    def test_exempt_sales(self):
        material, food = self.goods("Wheat"), self.goods("Flour", "Exempt goods")
        self.buy(material, 10, 100, taxes=GST)
        self.move("Repack", [(material, 5, 0), (food, 5, 200, True)])
        self.sell(food, 2)
        result = self.make()
        self.assertIn("100.0% of the sales are exempt", result.to_check)
        self.assertIn("Create an FBR Stock Statement for this month", result.to_check)
        doc = self.state(submit=True)
        self.assertEqual(self.quantities(doc.items[0]), [0, 10, 0, 5, 0, 5])
        result.save()
        self.assertEqual((self.rows(result)["7"], self.rows(result)["8"]), (90, 90))
        self.assertNotIn("Create an FBR Stock Statement", result.to_check)
        # What was entered by hand before there was a statement
        result.append("adjustments", {"row": "7", "reason": "Exempt supplies", "amount": 90})
        result.save()
        self.assertRegex(result.to_check, r"Row 7 has .*90\.00 without your adjustment")
        # FBR compares the annexes with each other.
        result.adjustments[0].update({"row": "1", "amount": 10})
        result.save()
        self.assertRegex(result.to_check, r"Rows 1 to 4 have .*190\.00 of input tax, but .* has .*180\.00")

    def test_refunds(self):
        item = self.goods("Exported")
        self.buy(item, 10, 100, taxes=GST)
        self.sell_abroad(item, 4)
        result = self.make(refund_claimed=100)
        self.assertIn("FBR pays no refund without Annex-H", result.to_check)
        self.state(submit=True)
        result.save()
        self.assertRegex(result.to_check, r"FBR will refund .*72\.00 at most")
        result.refund_claimed = 72
        result.save()
        self.assertNotIn("at most", cstr_(result.to_check))
        self.assertEqual(self.rows(result)["30"], 108)

    def test_earlier_months_had_one(self):
        item = self.goods("Bought before")
        self.buy(item, 1, 100, taxes=GST, posting_date=self.last_month)
        self.state(from_date=self.last_month, submit=True)
        self.assertIn("this one has none", self.make().to_check)


class TestStatementByHand(StatementTestCase):
    def setUp(self):
        super().setUp()
        self.goods_item = self.goods("Coal")
        self.buy(self.goods_item, 10, 100, taxes=GST)

    def test_what_people_change(self):
        doc = self.state()
        doc.items[0].update({"exempt_qty": 4, "taxable_qty": 1})
        doc.save()
        self.assertEqual((doc.items[0].closing_qty, doc.tax_on_exempt, doc.closing_tax), (5, 72, 90))
        doc.items[0].exempt_qty = 10
        with self.assertRaisesRegex(frappe.ValidationError, "more of .*Coal.* was used than there was"):
            doc.save()
        # Without rows it is filled in again.
        doc.reload()
        doc.set("items", [])
        doc.save()
        self.assertEqual(self.quantities(doc.items[0]), [0, 10, 0, 0, 0, 10])

    def test_paisas_stay_with_the_goods(self):
        row = frappe._dict(received_qty=3, received_value=100, received_tax=0.01, taxable_qty=1, exempt_qty=2)
        row.set = row.__setitem__
        fbr_stock_statement.calculate_row(row)
        self.assertEqual((row.taxable_value + row.exempt_value, row.closing_value), (100, 0))
        self.assertEqual((flt(row.taxable_tax + row.exempt_tax, 2), row.closing_tax), (0.01, 0))

    def test_revised_statement(self):
        doc = self.state(submit=True)
        doc.cancel()
        self.sell(self.goods_item, 1)
        revised = self.state()
        self.assertEqual(revised.name, f"{doc.name}-1")
        self.assertEqual(self.quantities(revised.items[0]), [0, 10, 1, 0, 0, 9])

    def test_who_may_use_it(self):
        accountant = self.user("Accounts User")
        with self.set_user(accountant):
            doc = self.state()
            self.assertEqual(len(doc.items), 1)
            self.assertRaises(frappe.PermissionError, doc.submit)
        with self.set_user(self.user("Stock User")):
            self.assertRaises(frappe.PermissionError, self.state, from_date=self.last_month)

    def test_months(self):
        with self.assertRaisesRegex(frappe.ValidationError, "not begun yet"):
            self.state(from_date=add_months(nowdate(), 1))
        empty = self.state(from_date=add_months(get_first_day(nowdate()), -3))
        self.assertFalse(empty.items)
        self.assertRaisesRegex(frappe.ValidationError, "Nothing was bought in this month", empty.submit)
        month = formatdate(self.last_month, "MMMM yyyy")
        message = self.run_report("Annex-F", self.last_month, add_days(self.month, -1))[1]
        self.assertIn(f"There is no FBR Stock Statement for {month}", message)

    def test_types(self):
        for expected, code, item, is_material, is_sold in (
            ("Machinery", "8445.1900", {"is_fixed_asset": 1}, False, False),
            ("Other fixed assets", "9403.1000", {"is_fixed_asset": 1}, False, False),
            ("Direct raw material", "5201.0010", {"is_stock_item": 1}, True, False),
            ("Same-state goods", "5201.0010", {"is_stock_item": 1}, False, True),
            ("Dyes and Chemicals", "3204.1100", {"is_stock_item": 1}, True, False),
            ("Packing material", "4819.1000", {"is_stock_item": 1}, True, False),
            ("Utilities (electricity, gas)", "2716.0000", {}, False, False),
            ("Alternate energy (furnace oil, diesel, coal etc.)", "2710.1931", {}, False, False),
            ("Oil and lubricants", "2710.1951", {}, False, False),
            ("Services", "9815.9000", {}, False, False),
            ("Services", "", {}, False, False),
            ("Processing charges", "", {"custom_sale_type": "Processing/Conversion of Goods"}, False, False),
            ("Others", "4820.1000", {}, False, False),
        ):
            row = frappe._dict(hs_code=code)
            self.assertEqual(guess_item_type(row, frappe._dict(item), is_material, is_sold), expected, code)
        options = frappe.get_meta("FBR Stock Statement Item").get_field("item_type").options
        # The first one would be the default.
        self.assertEqual(options.split("\n"), ["", *fbr_stock_statement.ITEM_TYPES])
        self.assertEqual(self.goods("Other", STANDARD), "_FBR Goods Other")


def cstr_(value):
    return value or ""
