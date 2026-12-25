import frappe
from frappe.utils import nowdate, random_string

from fbr_e_invoicing.api.fbr_purchase_type import TYPE_FIELD, get_purchase_type
from fbr_e_invoicing.api.test_fbr_annexes import AnnexTestCase

REDUCED, EXEMPT = "Goods at Reduced Rate", "Exempt goods"
STANDARD_AT_FBR = "Goods at standard rate (default)"
SRO = {"custom_fbr_sro_schedule_no": "EIGHTH SCHEDULE Table 1", "custom_fbr_sro_item_serial_no": "82"}


class TestPurchaseType(AnnexTestCase):
    def make_item(self, sale_type=None, **values):
        return self._item(f"_FBR {random_string(6)}", sale_type, **values)

    def get(self, item, value=1000, **values):
        """What a row with this item and this tax is"""
        row = frappe._dict(item_code=item, base_net_amount=value, sales_tax=0, service_tax=0, rate=0)
        found = get_purchase_type(row.update(values))
        return found.name, found.rate, found.sro_schedule_no, found.sro_item_serial_no

    def test_same_as_on_the_item(self):
        details = tuple(SRO.values())
        reduced = self.make_item(REDUCED, **SRO)
        self.assertEqual(self.get(reduced, sales_tax=10, rate=1), (REDUCED, "1%", *details))
        # A supplier who charges nothing sells the same goods.
        self.assertEqual(self.get(reduced), (REDUCED, "0%", *details))
        exempt = self.make_item(EXEMPT, **SRO)
        self.assertEqual(self.get(exempt), (EXEMPT, "Exempt", *details))
        self.assertEqual(self.get(self.item), (STANDARD_AT_FBR, "0%", "", ""))

    def test_the_tax_says_otherwise(self):
        """The SRO of the item does not belong to a purchase of another type."""
        exempt, reduced = self.make_item(EXEMPT, **SRO), self.make_item(REDUCED, **SRO)
        for item in (exempt, reduced):
            self.assertEqual(self.get(item, sales_tax=180, rate=18), (STANDARD_AT_FBR, "18%", "", ""))
        self.assertEqual(self.get(exempt, sales_tax=50, rate=5), (REDUCED, "5%", "", ""))
        self.assertEqual(self.get(self.item, sales_tax=50, rate=5), (REDUCED, "5%", "", ""))

    def test_items_that_are_only_bought(self):
        bare = self.make_item(custom_hs_code=None)
        for values, expected in (
            ({"sales_tax": 180, "rate": 18}, (STANDARD_AT_FBR, "18%")),
            # Entered as an amount, and rounded by the supplier
            ({"sales_tax": 181}, (STANDARD_AT_FBR, "18.1%")),
            ({"sales_tax": 250, "rate": 25}, ("Goods as per SRO.297(|)/2023", "25%")),
            ({"sales_tax": 100, "rate": 10}, (REDUCED, "10%")),
            ({"service_tax": 160}, ("Services", "16%")),
            # Exempt, or from somebody who is not registered: nobody can tell.
            ({}, ("", "0%")),
            ({"value": 0, "sales_tax": 5}, ("", "0%")),
        ):
            self.assertEqual(self.get(bare, **values)[:2], expected, values)
        self.assertEqual(self.get(None, sales_tax=180, rate=18)[0], STANDARD_AT_FBR)

    def test_retail_price_and_tax_per_unit(self):
        printed = self.make_item("3rd Schedule Goods", custom_fbr_retail_price=1300)
        self.assertEqual(self.get(printed, sales_tax=234)[:2], ("3rd Schedule Goods", "18%"))
        chlorate = self.make_item(
            "Potassium Chlorate", custom_fbr_rate="18% along with rupees 60 per kilogram", **SRO
        )
        self.assertEqual(
            self.get(chlorate, sales_tax=240, rate=18)[:2],
            ("Potassium Chlorate", "18% along with rupees 60 per kilogram"),
        )

    def test_chosen_in_the_row(self):
        """It goes to Annex-A, also when it is chosen after the invoice was submitted."""
        doc = self.purchase(self.supplier, taxes=(("GST 18%", 5),))
        [line] = self.run_report("Annex-A")[0]
        self.check(line, **{"Purchase Type": REDUCED, "Rate": "5%", "SRO No./Schedule No.": ""})
        doc.items[0].update({TYPE_FIELD: "Mobile Phones", **SRO})
        doc.save()
        [line] = self.run_report("Annex-A")[0]
        expected = {
            "Purchase Type": "Mobile Phones",
            "SRO No./Schedule No.": "EIGHTH SCHEDULE Table 1",
            "Item Sr. No.": "82",
        }
        self.check(line, **expected)

    def test_names_of_fbrs_list_in_the_annexes(self):
        """The app splits some of them up by test case. FBR's portal does not."""
        self.invoice(submit=True)
        self.purchase(self.supplier)
        self.assertEqual(self.run_report("Annex-C")[0][0]["Sale Type"], STANDARD_AT_FBR)
        [line] = self.run_report("Annex-A")[0]
        self.check(
            line, **{"Purchase Type": STANDARD_AT_FBR, "Rate": "18%", "Document Date": line["Document Date"]}
        )
        self.assertEqual(str(line["Document Date"]), nowdate())
