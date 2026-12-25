import frappe
from frappe.utils import add_days, formatdate, nowdate, random_string

from fbr_e_invoicing.api.fbr_precheck import ISLAMABAD, SCENARIOS_WITH_SRO, check_payload
from fbr_e_invoicing.api.fbr_provisions import PROVISION
from fbr_e_invoicing.api.fbr_scenarios import get_examples
from fbr_e_invoicing.api.fbr_taxpayer import INACTIVE, STATUS_FIELD
from fbr_e_invoicing.api.fbr_test_case import STANDARD, FBRTestCase
from fbr_e_invoicing.api.fbr_validation import get_messages

REGISTERED, UNREGISTERED = "Registered", "Unregistered"
FURTHER_TAX = "Further Tax is usually charged"
SRO = "FBR usually wants SRO / Schedule No"


class TestSaleTypes(FBRTestCase):
    """What is wrong with an invoice, beyond its amounts, depends on the sale type."""

    def setUp(self):
        super().setUp()
        # What the library says is read once in a request.
        frappe.local.request_cache.clear()

    def check(self, scenario, buyer=REGISTERED, province="PUNJAB", **item):
        value, rate = item.get("valueSalesExcludingST", 100), item.get("rate", "18%")
        tax = value * float(rate.strip("%")) / 100 if rate.endswith("%") else 0
        payload = {
            "invoiceDate": nowdate(),
            "sellerNTNCNIC": "1234567",
            "sellerBusinessName": "Seller",
            "sellerProvince": province,
            "sellerAddress": "Mall Road",
            "buyerNTNCNIC": "7654321",
            "buyerBusinessName": "Buyer",
            "buyerProvince": "SINDH",
            "buyerAddress": "Karachi",
            "buyerRegistrationType": buyer,
            "scenarioId": scenario,
            "items": [
                {
                    "hsCode": "0101.2100",
                    "uoM": "KG",
                    "quantity": 1,
                    "valueSalesExcludingST": value,
                    "salesTaxApplicable": tax,
                    "saleType": get_examples()[scenario]["sale_type"],
                    "rate": rate,
                    **item,
                }
            ],
        }
        errors, warnings = check_payload(payload)
        return " ".join(errors), " ".join(warnings)

    def test_sro_that_fbr_wants(self):
        self.assertEqual(
            {scenario for scenario, example in get_examples().items() if example.get("sro_schedule_no")},
            SCENARIOS_WITH_SRO,
        )
        reduced = {"rate": "10%", "sroScheduleNo": "EIGHTH SCHEDULE Table 1"}
        self.assertIn(SRO, self.check("SN005", **reduced)[1])
        self.assertEqual(self.check("SN005", **reduced, sroItemSerialNo="90"), ("", ""))
        self.assertEqual(self.check("SN001"), ("", ""))
        # The provinces tax services with laws of their own.
        self.assertNotIn(SRO, self.check("SN019", rate="5%")[1])
        self.assertIn(SRO, self.check("SN019", rate="5%", province=ISLAMABAD)[1])

    def test_sro_that_does_not_apply_any_more(self):
        hybrids = {"rate": "8.5%", "sroScheduleNo": "8th Schedule Table I", "sroItemSerialNo": "73"}
        ended = f"8th Schedule Table I, 73 ended on {formatdate('2026-06-30')}"
        self.assertIn(ended, self.check("SN005", **hybrids)[1])
        today, schedule = nowdate(), f"SRO {random_string(5)}"
        for serial, dates in (
            ("1", {"valid_from": add_days(today, 1)}),
            ("2", {"valid_from": today, "valid_until": today}),
        ):
            values = {"schedule": schedule, "serial_no": serial, "description": "Goods", **dates}
            frappe.get_doc(doctype=PROVISION, **values).insert()
        frappe.local.request_cache.clear()
        texts = [
            self.check("SN005", rate="1%", sroScheduleNo=schedule, sroItemSerialNo=serial)[1]
            for serial in ("1", "2", "3")
        ]
        self.assertIn(f"{schedule}, 1 only applies from", texts[0])
        self.assertEqual(texts[1:], ["", ""])

    def test_further_tax(self):
        details = {"sroScheduleNo": "SRO", "sroItemSerialNo": "1"}
        for scenario in ("SN001", "SN002", "SN005", "SN024"):
            self.assertIn(FURTHER_TAX, self.check(scenario, UNREGISTERED, **details)[1], scenario)
            self.assertNotIn(FURTHER_TAX, self.check(scenario, REGISTERED, **details)[1], scenario)
        for scenario, rate in (("SN003", "18%"), ("SN006", "Exempt"), ("SN007", "0%"), ("SN026", "18%")):
            _errors, warnings = self.check(scenario, UNREGISTERED, rate=rate, **details)
            self.assertNotIn(FURTHER_TAX, warnings, scenario)
        # SRO 648(I)/2013: sugar by its code, all fertilizers by their chapter
        for code in ("1701.9910", "3105.3000", "6309.0000"):
            self.assertNotIn(FURTHER_TAX, self.check("SN001", UNREGISTERED, hsCode=code)[1], code)

    def test_registered_customer_who_is_not_active(self):
        frappe.db.set_value("Customer", self.customer, STATUS_FIELD, INACTIVE)
        exempt = self._item(f"_FBR {random_string(6)}", "Exempt goods")
        for item, taxes, is_due in ((self.item, (("GST 18%", 18),), True), (exempt, (), False)):
            doc = self.invoice(items=[{"item_code": item, "qty": 1, "rate": 100}], taxes=taxes)
            errors, warnings = get_messages(doc)
            self.assertEqual(errors, [])
            self.assertEqual("Active Taxpayers List" in " ".join(warnings), is_due, warnings)

    def test_cotton_of_ginners(self):
        self.assertIn("only for registered buyers", self.check("SN009", UNREGISTERED)[0])
        self.assertEqual(self.check("SN009"), ("", ""))

    def test_electricity_for_retailers(self):
        details = {"sroScheduleNo": "SRO", "sroItemSerialNo": "1"}
        for value, rate, is_refused in ((20000, "5%", False), (20001, "5%", True), (20001, "7.5%", False)):
            _errors, warnings = self.check("SN013", rate=rate, valueSalesExcludingST=value, **details)
            self.assertEqual("7.5%" in warnings, is_refused, (value, rate))

    def test_steel_and_potassium_chlorate(self):
        self.assertIn("Toll Manufacturing", self.check("SN016", hsCode="7214.9990")[1])
        self.assertEqual(self.check("SN016"), ("", ""))
        details = {"sroScheduleNo": "SRO", "sroItemSerialNo": "1"}
        self.assertIn("in KG", self.check("SN022", uoM="MT", **details)[1])
        self.assertEqual(self.check("SN022", **details), ("", ""))

    def test_sale_type_of_each_row_counts(self):
        cotton = self._item(f"_FBR {random_string(6)}", "Cotton ginners")
        self.assertEqual(frappe.db.get_value("Item", self.item, "custom_sale_type"), STANDARD)
        walk_in = self._party("Customer", f"_FBR Walk-in {random_string(5)}")
        rows = [{"item_code": code, "qty": 1, "rate": 100} for code in (self.item, cotton)]
        errors, warnings = get_messages(self.invoice(customer=walk_in, items=rows))
        self.assertTrue(
            [error for error in errors if error.startswith("Row 2: FBR accepts the Sale Type of")]
        )
        self.assertIn("Row 1: Further Tax is usually charged to unregistered buyers", warnings)
