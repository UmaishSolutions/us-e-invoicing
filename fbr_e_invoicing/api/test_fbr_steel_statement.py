import frappe
from frappe.utils import add_days, add_months, flt, formatdate, get_first_day, getdate, nowdate

from fbr_e_invoicing.api import fbr_steel_statement
from fbr_e_invoicing.api.fbr_return import get_booking
from fbr_e_invoicing.api.fbr_steel_statement import (
    BARS,
    BILLETS,
    INGOTS,
    NAMES_ON_FORM,
    OWN_BARS,
    PLATES,
    SCRAP,
    STATEMENT,
    TOTAL,
)
from fbr_e_invoicing.api.test_fbr_annexes import AnnexTestCase
from fbr_e_invoicing.api.test_fbr_customs import GOODS

STEEL, SHIPS = "Steel melting and re-rolling", "Ship breaking"
GST = (("GST 18%", 18),)
# A price of steel bars from which the minimum values are round: 236,000 with tax are 200,000 without.
BAR_PRICE = 237500


class SteelTestCase(AnnexTestCase):
    def setUp(self):
        super().setUp()
        self.month = get_first_day(nowdate())
        self.last_month = add_months(self.month, -1)
        self.billets = self.steel("Billets 100x100", custom_hs_code="7207.1110")

    def steel(self, name, sale_type=STEEL, **values):
        return self._item(f"_FBR {name}", sale_type, **{"item_name": name, "stock_uom": "Kg", **values})

    def sell(self, item, qty, rate, **values):
        row = {"item_code": item, "qty": qty, "rate": rate}
        return self.invoice(items=[row], taxes=GST, submit=True, set_posting_time=1, **values)

    def state(self, units=0, submit=False, **values):
        """A statement with one meter of the electricity company"""
        values = {"from_date": nowdate(), "bar_price": BAR_PRICE, **values}
        if units:
            values["meters"] = [{"consumer_no": "24 11111 0000001", "units": units}]
        doc = frappe.get_doc({"doctype": STATEMENT, "company": self.company.name, **values}).insert()
        return doc.submit() if submit else doc

    def check_products(self, line, amounts):
        """`amounts`: {product: amount}, with the names that this app gives them"""
        self.check(line, **{NAMES_ON_FORM[product]: amount for product, amount in amounts.items()})


class TestSteel(SteelTestCase):
    def test_more_electricity_than_the_supplies_need(self):
        self.sell(self.billets, 100000, 180)
        # Below the minimum of 170,000 a ton
        self.sell(self.billets, 10000, 150)
        doc = self.state(units=91000, main_product=BILLETS)
        self.assertEqual(
            (doc.value_of_bars, doc.value_of_billets, doc.value_of_ingots, doc.value_of_plates),
            (200000, 170000, 160000, 150000),
        )
        self.assertEqual(
            [(row.product, row.quantity, row.value, row.minimum_value, row.tax) for row in doc.supplies],
            [
                (BILLETS, 10, 1500000, 1700000, 306000),
                (BILLETS, 100, 18000000, 17000000, 3240000),
            ],
        )
        # 110 tons need 77,000 units. The other 14,000 are 20 tons.
        tax = 20 * 170000 * 0.18
        self.assertEqual((doc.adjustment, doc.carried_forward, doc.ship_adjustment), (tax, tax, 0))
        self.assertRegex(doc.to_check, r"higher than what was charged for: Billets 100x100\. .*36,000\.00")

        lines = {line["Ref."]: line for line in self.run_report("Annex-K")[0]}
        self.check(lines["A1"], Total=91000)
        self.check_products(lines["B"], {BILLETS: 110, BARS: 0, TOTAL: None})
        self.check_products(lines["E"], {BILLETS: 77000, TOTAL: 77000})
        self.check_products(lines["F"], {BILLETS: None, TOTAL: 14000})
        self.check_products(lines["H"], {BILLETS: 20, TOTAL: 20})
        self.check_products(lines["I"], {BILLETS: 3400000})
        self.check(lines["L"], Total=tax)
        lines = fbr_steel_statement.get_annex_k(self.company.name, self.month, nowdate())
        self.assertEqual("".join(line["column_1"] for line in lines if line.get("is_money")), "CDIJKLM")
        self.assertEqual(self.run_report("Annex-K Part B")[0], [])

        result = self.make()
        self.assertIn(f"{doc.name} is still a draft", result.to_check)
        doc.submit()
        self.assertTrue(result.is_outdated())
        result.save()
        output = (18000000 + 1500000) * 0.18
        self.assertEqual((self.rows(result)["9"], self.rows(result)["19"]), (output, tax))
        self.assertEqual(result.output_tax, output + tax)

    def test_months_of_a_financial_year(self):
        """What was paid for the minimum production comes back in a month with more supplies."""
        values = {"main_product": BILLETS, "own_power_rate": 20}
        before = self.state(units=70000, from_date=self.last_month, submit=True, **values)
        tax = 100 * 170000 * 0.18
        self.assertEqual((before.adjustment, before.carried_forward), (tax, tax))
        self.sell(self.billets, 40000, 200)
        doc = self.state(units=0)
        same_year = fbr_steel_statement.is_same_year(self.last_month, self.month, self.company.name)
        self.assertEqual(flt(doc.brought_forward), tax if same_year else 0)
        self.assertEqual((doc.main_product, doc.meters[0].consumer_no), (BILLETS, "24 11111 0000001"))
        self.assertEqual(doc.own_power_rate, 20)
        self.assertIn("Enter the units that the meters have counted", doc.to_check)
        self.assertRaisesRegex(frappe.ValidationError, "Enter the units", doc.submit)
        doc.reload()
        doc.meters[0].units = 7000
        doc.brought_forward = tax
        doc.save()
        # 40 tons need 28,000 units, 21,000 more than there were: 30 tons.
        self.assertEqual((doc.adjustment, doc.carried_forward), (-tax * 0.3, tax * 0.7))
        # Never more than was paid before
        doc.brought_forward = 1000
        doc.save()
        self.assertEqual((doc.adjustment, doc.carried_forward), (-1000, 0))
        frappe.db.delete("Fiscal Year Company", {"company": self.company.name})
        for day, other, expected in (
            ("2026-06-30", "2026-07-01", False),
            ("2026-07-01", "2027-06-30", True),
        ):
            years = [fbr_steel_statement._get_tax_year(date) for date in (day, other)]
            self.assertEqual(years[0] == years[1], expected)

    def test_since_when_own_power_is_taxed(self):
        for month, product, rate in (
            ("2026-06-01", BILLETS, 0),
            ("2026-07-01", BILLETS, 35),
            ("2026-09-01", BARS, 0),
            ("2026-10-01", BARS, 35),
        ):
            values = {"from_date": month, "to_date": month, "main_product": product}
            doc = frappe.get_doc({"doctype": STATEMENT, "company": self.company.name, **values})
            fbr_steel_statement.begin(doc)
            self.assertEqual(doc.own_power_rate, rate, (month, product))

    def test_products(self):
        guess = fbr_steel_statement.guess_product
        for expected, code, name, scenario, makes in (
            (BILLETS, "7207.1110", "MS 100", "SN003", []),
            (INGOTS, "", "Bala Grade 60", "SN003", []),
            (BARS, "7214.1010", "Bars 12 mm", "SN003", []),
            (OWN_BARS, "7214.1010", "Bars 12 mm", "SN003", [BILLETS]),
            (PLATES, "7208.0000", "Ship Plates", "SN004", []),
            (SCRAP, "7204.4910", "Melting Scrap", "SN004", []),
        ):
            row = frappe._dict(hs_code=code, item_name=name)
            self.assertEqual(guess(row, scenario, makes), expected, name)
        options = frappe.get_meta("FBR Steel Statement Supply").get_field("product").options
        # The first one would be the default.
        self.assertEqual(options.split("\n"), ["", *fbr_steel_statement.UNITS, *fbr_steel_statement.OF_SHIPS])

    def test_what_a_unit_weighs(self):
        pieces = self.steel("Bars 12 mm", stock_uom="Nos", uoms=[{"uom": "Kg", "conversion_factor": 0.1}])
        unknown = self.steel("Girders", stock_uom="Nos")
        self.sell(pieces, 50, 2500)
        self.sell(unknown, 3, 90000)
        abroad = self.export()
        self.sell(self.billets, 1000, 200, customer=abroad.customer, customer_address=abroad.customer_address)
        doc = self.state(units=1000)
        rows = {row.description: row for row in doc.supplies}
        # 10 kilograms each
        self.assertEqual((rows["Bars 12 mm"].quantity, rows["Girders"].quantity), (0.5, 0))
        self.assertIn("does not know how heavy these are: Girders", doc.to_check)
        rows["Girders"].quantity = 1.2
        doc.save()
        self.assertEqual({row.description: row for row in doc.supplies}["Girders"].minimum_value, 240000)
        self.assertNotIn("Billets 100x100", [row.description for row in doc.supplies if row.tax < 0])

    def test_power(self):
        """STGO 31 of 2026: tax on the own power is paid beforehand, and only then is it in the return."""
        self.purchase(self.supplier, rate=100000)
        self.sell(self.billets, 1000, 200)
        doc = self.state(units=600, main_product=BILLETS, own_power_rate=35)
        doc.append("meters", {"consumer_no": "Generator", "is_own": 1, "units": 100})
        doc.meters[0].additional_tax = 3000
        doc.save()
        self.assertEqual((doc.own_power_tax, doc.grid_power_tax, doc.adjustment), (3500, 3000, 0))
        due_date = formatdate(add_days(add_months(self.month, 1), 4))
        self.assertRegex(doc.to_check, rf"Pay .*3,500\.00 of tax on your own generation by {due_date}")
        doc.submit()
        payable = self.account_of("Sales Tax Payable to FBR", "GST 18%")
        result = self.make(no_input_tax_limit=1, payable_account=payable)
        rows = self.rows(result)
        self.assertEqual((rows["1"], rows["1a"], rows.get("23c")), (15000, 3000, None))
        self.assertIn(f"Enter the CPR No in {doc.name}", result.to_check)

        doc.reload()
        doc.own_power_cpr = " ST-20261105-0001 "
        doc.save()
        self.assertEqual((doc.own_power_cpr, "special PSID" in doc.to_check), ("ST-20261105-0001", False))
        self.assertTrue(result.is_outdated())
        result.save()
        self.assertIn("You have paid it already, with the CPR ST-20261105-0001.", result.to_check)
        result.submit()
        rows = self.rows(result)
        self.assertEqual((rows["1"], rows["1a"], rows["5"], rows["23c"]), (15000, 6500, 21500, 3500))
        # 36,000 of output tax
        self.assertEqual(rows["37"], 36000 - 21500 + 3500)
        self.assertEqual(dict(get_booking(result)), {self.account("GST 18%"): 18000, payable: -18000})

    def test_what_is_missing(self):
        self.assertNotIn("Annex-K", self.make().to_check or "")
        frappe.db.delete("FBR Sales Tax Return")
        self.assertTrue(fbr_steel_statement.is_used(self.company.name))
        self.sell(self.billets, 1000, 200)
        self.assertIn("Create an FBR Steel Statement", self.make().to_check)
        doc = self.state(units=700, bar_price=0)
        self.assertIn("Enter the retail price of steel bars", doc.to_check)
        self.assertRaisesRegex(frappe.ValidationError, "Retail Price of Steel Bars", doc.submit)
        doc.reload()
        doc.bar_price = BAR_PRICE
        doc.save()
        self.assertEqual(doc.value_of_billets, 170000)
        # A new price changes what followed from the old one, and not what somebody has entered.
        doc.value_of_ingots = 155000
        doc.save()
        doc.bar_price = 119500
        doc.save()
        self.assertEqual((doc.value_of_billets, doc.value_of_ingots), (85000, 155000))
        doc.submit()
        self.assertFalse(doc.is_outdated())
        self.sell(self.billets, 10, 200)
        self.assertTrue(doc.is_outdated())

    def test_filling_it_in_again(self):
        self.sell(self.billets, 1000, 200)
        doc = self.state(units=700)
        doc.supplies[0].product = INGOTS
        doc.save()
        self.assertEqual(doc.supplies[0].product, INGOTS)
        doc.meters = []
        doc.supplies = []
        doc.save()
        self.assertEqual((doc.supplies[0].product, doc.meters), (BILLETS, []))


class TestShips(SteelTestCase):
    def test_ships(self):
        plates = self.steel("Ship Plates", SHIPS, stock_uom="Tonne", custom_hs_code="7208.5190")
        scrap = self.steel("Ship Scrap", SHIPS, stock_uom="Tonne", custom_hs_code="7204.4910")
        self.sell(plates, 200, 160000)
        self.sell(scrap, 50, 100000)
        vessel = {**GOODS, "description": "MV Sample", "hs_code": "8908.0000", "qty": 1200, "uom": "Tonne"}
        self._item("_FBR Vessel", SHIPS, custom_hs_code="8908.0000")
        declared = self.declare(items=[vessel], collectorate="MCC Gadani")
        doc = self.state(value_of_scrap=100000)
        [ship] = doc.ships
        self.assertEqual(
            (ship.ship_no, ship.gd_detail, ship.ldt, ship.months, str(ship.first_month)),
            ("MV Sample", declared.gd_no, 1200, 1, str(self.month)),
        )
        self.assertIn("how many months it takes to break these ships", doc.to_check)
        ship.months = 3
        doc.save()
        # 85% of 1,200 tons in three months, and 250 were sold: 90 are missing, as many plates as before.
        self.assertEqual((ship.minimum_production, ship.quantity_adjustment), (340, 90))
        tax = flt((72 * 150000 + 18 * 100000) * 0.18, 2)
        self.assertEqual((doc.ship_adjustment, doc.ship_carried_forward, doc.adjustment), (tax, tax, 0))
        lines = {line["Ref."]: line for line in self.run_report("Annex-K Part B")[0]}
        self.check_products(lines["N"], {PLATES: 200, SCRAP: 50, TOTAL: 250})
        self.check_products(lines["W"], {PLATES: 72, SCRAP: 18})
        self.check(lines["AA"], Total=tax)
        [line] = self.run_report("Annex-K Ships")[0]
        self.check(
            line, **{"Ship No.": "MV Sample", "LDT (MT)": 1200, "Minimum Production for the month": 340}
        )
        self.assertEqual(self.run_report("Annex-K")[0], [])
        doc.submit()
        self.assertEqual(self.rows(self.make())["20"], tax)

    def test_how_long_a_ship_counts(self):
        ship = {
            **{"ship_no": "MV Sample", "gd_detail": "GDN-1", "ldt": 1000, "months": 2},
            "first_month": self.last_month,
        }
        before = self.state(from_date=self.last_month, ships=[ship], submit=True)
        self.assertEqual(before.ships[0].minimum_production, 425)
        doc = self.state()
        self.assertEqual([row.minimum_production for row in doc.ships], [425])
        doc.ships[0].first_month = add_months(self.last_month, -1)
        doc.save()
        self.assertEqual(doc.ships[0].minimum_production, 0)
        doc.ships[0].months = 0
        self.assertRaisesRegex(frappe.ValidationError, "one month at least", doc.save)

    def test_who_may_use_it(self):
        with self.set_user(self.user("Accounts User")):
            doc = self.state(units=700)
            doc.run_method("onload")
            [part] = doc.get_onload("parts")
            # Those who have made neither billets nor ingots roll them.
            self.assertEqual(doc.main_product, BARS)
            # Without supplies the units count for the main product.
            self.assertEqual(part["names"], [doc.main_product, TOTAL])
            self.assertEqual([row["reference"] for row in part["rows"]], list("ABCDEFGHIJKLM"))
            self.assertEqual({len(row["amounts"]) for row in part["rows"]}, {2})
            self.assertRaises(frappe.PermissionError, doc.submit)
        with self.set_user(self.user("Stock User")):
            self.assertRaises(frappe.PermissionError, self.state, from_date=self.last_month)
        self.assertEqual(doc.name, f"{self.company.abbr}-Steel-{getdate():%Y-%m}")
        self.assertEqual(getdate(doc.to_date), add_days(add_months(self.month, 1), -1))
