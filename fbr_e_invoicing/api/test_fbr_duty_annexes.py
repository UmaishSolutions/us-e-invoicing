import frappe
from frappe.utils import add_months, flt, getdate

from fbr_e_invoicing.api.build_fbr_payload import build_invoice_payload
from fbr_e_invoicing.api.fbr_return import get_booking
from fbr_e_invoicing.api.fbr_test_case import STANDARD
from fbr_e_invoicing.api.test_fbr_annexes import AnnexTestCase

DUTY = "Federal Excise Duty (FED)"
WITH_DUTY = (("GST 18%", 18), (DUTY, 5))


class DutyTestCase(AnnexTestCase):
    def sell(self, item, qty=1, rate=1000, taxes=(), item_tax_template=None, **values):
        row = {"item_code": item, "qty": qty, "rate": rate, "item_tax_template": item_tax_template}
        return self.invoice(items=[row], taxes=taxes, custom_submit_to_fbr=0, submit=True, **values)

    def by_number(self, annex):
        return {line["Sr."]: line for line in self.run_report(annex)[0]}


class TestExciseDuty(DutyTestCase):
    def test_goods_and_services(self):
        self.invoice(taxes=WITH_DUTY, submit=True)
        # Collected as if it was sales tax: it is in row 9 of the return, and not here.
        self.sell(self._item("_FBR Oil", "Goods (FED in ST Mode)"), taxes=((DUTY, 17),))
        self.export()
        with_duty, without = (
            frappe.get_doc(
                doctype="Item Tax Template",
                title=f"_FBR Duty {rate}%",
                company=self.company.name,
                taxes=[{"tax_type": self.account(DUTY), "tax_rate": rate}],
            )
            .insert()
            .name
            for rate in (5, 0)
        )
        templates = [{"item_tax_template": name} for name in (with_duty, without)]
        exempt = self._item("_FBR Exempt", "Exempt goods", taxes=templates)
        self.sell(exempt, rate=300, item_tax_template=without)
        rows = self.by_number("Annex-E")
        self.check(rows["1"], Value=200, FED=10)
        self.check(
            rows["i"],
            **{"Type": "Goods", "Price/Unit": 100, "Quantity": 2, "Value": 200, "Duty Rate": "5%", "FED": 10},
        )
        self.assertEqual([rows[row]["Value"] for row in ("3", "4", "5")], [200, 0, 300])
        self.assertEqual([rows[row]["FED"] for row in ("7", "9", "11")], [10, 0, 10])
        tax = self.rows(self.make())
        self.assertEqual((tax["9"], tax["33"], tax["35"]), (36 + 170, 10, tax["32"] + 10))

    def test_natural_gas(self):
        gas = self._item("_FBR Gas", STANDARD, custom_hs_code="2711.2100")
        self.sell(gas, qty=100, rate=50, taxes=WITH_DUTY)
        [line] = self.run_report("Annex-E1")[0]
        expected = {"Name of Well": "_FBR Gas", "Province": "Punjab", "Quantity": 100, "Rate": 2.5}
        self.check(line, **expected, **{"FED Paid": 250})
        rows = self.by_number("Annex-E")
        self.check(rows["1"], Value=0, FED=0)
        self.check(rows["2"], Quantity=100, FED=250)
        self.assertNotIn("i", rows)

    def test_duty_on_inputs(self):
        """Section 6 of the Federal Excise Act: it counts against what is due, and exporters get it back."""
        self.purchase(self.supplier, taxes=(("GST 18%", 18), (DUTY, 1)))
        self.invoice(taxes=WITH_DUTY, submit=True)
        doc = self.make()
        self.assertIn("10.00 of excise duty was paid on the purchases", doc.to_check)
        doc.update({"fed_on_inputs": 4, "fed_on_exports": 1})
        doc.save()
        self.assertNotIn("excise duty was paid", doc.to_check)
        self.assertEqual((self.rows(doc).get("31"), self.rows(doc)["33"], doc.fed_set_off), (None, 5, 5))
        doc.fed_on_exports = 20
        doc.save()
        self.assertEqual((self.rows(doc)["31"], self.rows(doc).get("33"), doc.fed_set_off), (14, None, 10))
        rows = self.by_number("Annex-E")
        self.assertEqual([rows[row]["FED"] for row in ("6", "7", "8", "9", "11")], [4, 6, 20, 14, 0])

    def test_duty_and_levies_in_the_books(self):
        levy = self.account_of("Petroleum Levy", "GST 18%", account_type="Tax")
        payable = self.account_of("Sales Tax Payable to FBR", "GST 18%")
        self.purchase(self.supplier, rate=100, taxes=(("GST 18%", 18), (DUTY, 4)))
        self.invoice(taxes=(*WITH_DUTY, ("Petroleum Levy", 10)), submit=True)
        doc = self.make(no_input_tax_limit=1, payable_account=payable, fed_on_inputs=3, submit=True)
        self.assertEqual(
            dict(get_booking(doc)),
            {
                self.account("GST 18%"): 36 - 18,
                # 1 of the 4 on the purchase stays where it is.
                self.account(DUTY): 10 - 3,
                levy: 20,
                payable: -(18 + 7 + 20),
            },
        )


class TestArrears(DutyTestCase):
    def test_arrears(self):
        last_year = add_months(getdate(), -12)
        doc = self.make(
            arrears=[
                {
                    **{"tax": "Sales Tax", "type": "Principal Amount", "amount": 100},
                    **{"tax_period": last_year, "details": "Order 7 of 2025"},
                },
                {"tax": "Sales Tax", "type": "Default Surcharge", "amount": 5},
                {"tax": "FED", "type": "Penalty", "amount": 7},
            ]
        )
        self.assertEqual(self.rows(doc), {"23": 105, "32": 105, "33": 7, "35": 112, "37": 112})
        self.assertEqual(getdate(doc.arrears[0].tax_period).day, 1)
        lines = self.run_report("Annex-G")[0]
        self.assertEqual([line["Amount"] for line in lines], [100, 5])
        expected = {
            "Type": "Principal Amount",
            "Tax Period": f"{last_year:%Y%m}",
            "Details": "Order 7 of 2025",
        }
        self.check(lines[0], **expected)
        rows = self.by_number("Annex-E")
        self.assertEqual([rows[row]["FED"] for row in ("10", "10a", "10c", "11")], [7, 0, 7, 7])
        page = frappe.get_print(doc.doctype, doc.name, "FBR Sales Tax Return")
        for text in ("Order 7 of 2025", "FED: Penalty", f"{last_year:%B %Y}"):
            self.assertIn(text, page)
        # What was entered as an adjustment before there was a table for it
        doc.append("adjustments", {"row": "23", "reason": "Order 7 of 2025", "amount": 100})
        doc.save()
        self.assertEqual(self.rows(doc)["23"], 205)
        self.assertRegex(doc.to_check, r"Row 23 has .*105\.00 without your adjustment")


class TestLevies(DutyTestCase):
    def test_petroleum_products(self):
        for name in ("Petroleum Levy", "Climate Support Levy"):
            self.account_of(name, "GST 18%", account_type="Tax")
        taxes = (("Petroleum Levy", 10), ("Climate Support Levy", 1))
        diesel = self._item("_FBR Diesel", "Petroleum Products", stock_uom="Litre")
        sold = self.sell(diesel, qty=1000, rate=200, taxes=taxes)
        [line] = self.run_report("Annex-L")[0]
        expected = {
            "Sr No": "1",
            "Sale Origination Province": "PUNJAB",
            "Document: Number": sold.name,
            "Sale Type": "Petroleum Products",
            "Quantity (liters)": 1000,
            "UoM (liters)": "Liter",
            "Value of Sales": 200000,
            "Rate of PDL": 20,
            "Amount of PDL": 20000,
            "Rate of CSL": 2,
            "Amount of CSL": 2000,
        }
        self.check(line, **expected)
        self.assertEqual(self.rows(self.make()), {"34": 20000, "34a": 2000, "35": 22000, "37": 22000})
        # They are no sales tax, neither here nor for the supplier of a customer.
        [item] = build_invoice_payload(frappe.get_doc("Sales Invoice", sold.name))["items"]
        self.assertEqual(flt(item["salesTaxApplicable"]), 0)
        self.purchase(self.supplier, taxes=(("Petroleum Levy", 10),))
        self.assertEqual(self.run_report("Annex-A")[0][0]["Sales Tax/FED in ST Mode"], 0)


class TestServices(DutyTestCase):
    def test_services_by_province(self):
        self.assertEqual(self.run_report("Annex-P")[0], [])
        service = self._item("_FBR Advice", "Services (FED in ST Mode)", custom_hs_code="9815.9000")
        self.sell(service, taxes=((DUTY, 16),))
        self.sell(service, rate=3000, taxes=((DUTY, 16),), custom_province="CAPITAL TERRITORY")
        self.invoice(submit=True)
        lines, message = self.run_report("Annex-P")
        by_area = {line["Province/Area from which service is provided"]: line for line in lines}
        self.assertEqual(len(lines), 8)
        value, tax = "Value of Services excluding Sales Tax", "Sales Tax Charged"
        self.check(by_area["Punjab"], **{value: 1000, tax: 160, "% age": "25%"})
        self.check(by_area["Capital Territory & Others"], **{value: 3000, tax: 480, "% age": "75%"})
        self.check(by_area["Sindh"], **{value: 0, tax: 0, "% age": "0%"})
        self.check(by_area["Total"], **{value: 4000, tax: 640, "% age": "100%"})
        self.assertIn("among the provinces", message)
