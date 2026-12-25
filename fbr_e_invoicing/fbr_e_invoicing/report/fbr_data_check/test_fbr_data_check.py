# Copyright (c) 2027, Umaish Solutions and contributors
# For license information, please see license.txt

from unittest.mock import patch

import frappe
from frappe.desk.query_report import run
from frappe.utils import formatdate, random_string

from fbr_e_invoicing.api.fbr_test_case import STANDARD, FBRTestCase
from fbr_e_invoicing.fbr_e_invoicing.report.fbr_data_check.fbr_data_check import execute
from fbr_e_invoicing.utils import SETTINGS


class TestFBRDataCheck(FBRTestCase):
    def problems(self, check_for):
        result = run("FBR Data Check", {"check_for": check_for, "company": self.company.name})["result"]
        return {row["name"]: row["problems"] for row in result if isinstance(row, dict)}

    def test_items(self):
        def item(sale_type=STANDARD, **values):
            return self._item(f"_FBR {random_string(6)}", sale_type, **values)

        if not frappe.db.exists("HS Code", "0101"):
            frappe.get_doc(doctype="HS Code", code_number="0101").insert()
        cases = {
            item(None, custom_hs_code=None): "HS Code. Sale Type.",
            item(custom_hs_code="0101"): "0000.0000",
            item("3rd Schedule Goods"): "Retail Price",
            item("Goods at Reduced Rate"): "SRO",
        }
        fine = item("3rd Schedule Goods", custom_fbr_retail_price=10)
        not_sold = item(None, is_sales_item=0)
        problems = self.problems("Items")
        for name, text in cases.items():
            self.assertIn(text, problems[name])
        self.assertFalse({self.item, fine, not_sold} & set(problems))

    def test_sale_types(self):
        def item(hs_code, sale_type=STANDARD, **values):
            if not frappe.db.exists("HS Code", hs_code):
                frappe.get_doc(doctype="HS Code", code_number=hs_code).insert()
            return self._item(f"_FBR {random_string(6)}", sale_type, custom_hs_code=hs_code, **values)

        frappe.local.request_cache.clear()
        ended = {
            "custom_fbr_sro_schedule_no": "EIGHTH SCHEDULE Table 1",
            "custom_fbr_sro_item_serial_no": "73",
        }
        car, cream = item("8703.2323"), item("3304.9910")
        hybrid = item("8703.4019", "Goods as per SRO.297(I)/2023", **ended)
        new = item("8703.2323", None)
        fine = {
            self.item,
            # The law does not name such goods, so there is nothing to say about them.
            item("0101.2100", None),
            item("8703.2323", "Goods as per SRO.297(I)/2023"),
            # Two laws name it. Which one applies depends on where it comes from.
            item("3304.9910", "3rd Schedule Goods", custom_fbr_retail_price=10),
            # Who sells decides here, not what is sold.
            item("8703.2323", "Processing/Conversion of Goods"),
            item("8703.2323", "Goods at zero-rate"),
        }
        filters = {"check_for": "Sale Types", "company": self.company.name}
        rows = {row["name"]: row for row in run("FBR Data Check", filters)["result"] if isinstance(row, dict)}
        self.assertEqual(rows[car]["provision"], "SRO 297(I)/2023 Table I, 3")
        self.assertEqual(rows[car]["its_sale_type"], "Goods as per SRO.297(I)/2023")
        self.assertEqual(rows[new]["law"], rows[car]["law"])
        self.assertIn("Vehicles, imported ready-made (CBU). 25%. Imported goods", rows[car]["problems"])
        self.assertIn("SRO 297(I)/2023 Table I, 10", rows[cream]["problems"])
        self.assertIn(f"73 ended on {formatdate('2026-06-30')}", rows[hybrid]["problems"])
        self.assertFalse(rows[hybrid].get("provision"))
        self.assertFalse(fine & set(rows))

    def test_defaults_of_the_item_group(self):
        def group(parent, **values):
            name = f"_FBR {random_string(6)}"
            return (
                frappe.get_doc(
                    doctype="Item Group",
                    item_group_name=name,
                    parent_item_group=parent,
                    is_group=1,
                    **values,
                )
                .insert()
                .name
            )

        code = "0101.2100"
        upper = group("All Item Groups", custom_hs_code=code, custom_sale_type="3rd Schedule Goods")
        lower = group(upper, custom_sale_type=STANDARD)
        empty = {"custom_hs_code": None, "item_group": lower}
        new = self._item(f"_FBR {random_string(6)}", None, **empty)
        fields = ["custom_hs_code", "custom_sale_type"]
        # The nearest group decides, field by field.
        self.assertEqual(frappe.db.get_value("Item", new, fields), (code, STANDARD))
        chosen = self._item(f"_FBR {random_string(6)}", "Exempt goods", **empty)
        self.assertEqual(frappe.db.get_value("Item", chosen, fields), (code, "Exempt goods"))
        # Emptied on purpose: saving does not fill it again.
        doc = frappe.get_doc("Item", chosen)
        doc.custom_hs_code = None
        doc.save()
        self.assertFalse(doc.custom_hs_code)

        filters = {"check_for": "Items", "company": self.company.name, "item_group": upper}
        found = [row["name"] for row in run("FBR Data Check", filters)["result"] if isinstance(row, dict)]
        self.assertEqual(found, [chosen])

    def test_accounts_users_see_what_they_may_read(self):
        name = self._item(f"_FBR {random_string(6)}", None)
        customer = self._party("Customer", f"_FBR {random_string(6)}", custom_province=None)
        filters = {"check_for": "Tax Templates", "company": self.company.name}
        with self.set_user(self.user("Accounts User")):
            self.assertIn(name, self.problems("Items"))
            self.assertIn(customer, self.problems("Customers"))
            self.assertIn("do not let you read", run("FBR Data Check", filters)["message"])

    def test_units_that_fbr_does_not_know(self):
        unit = frappe.get_doc(doctype="UOM", uom_name=f"_FBR {random_string(5)}").insert().name
        name = self._item(f"_FBR {random_string(6)}", STANDARD, stock_uom=unit)
        frappe.db.set_single_value(SETTINGS, "master_data_status", "Failed")
        self.assertNotIn(name, self.problems("Items"))
        frappe.db.set_single_value(SETTINGS, "master_data_status", "Up to Date")
        self.assertIn(f"FBR has no unit {unit}", self.problems("Items")[name])
        frappe.db.set_value("UOM", unit, "custom_fbr_uom", unit)
        self.assertNotIn(name, self.problems("Items"))

    def test_customers(self):
        def customer(**values):
            return self._party("Customer", f"_FBR {random_string(6)}", **values)

        cases = {
            customer(custom_province=None): "Province.",
            customer(tax_id="123"): "not an NTN",
            customer(custom_fbr_registration_type="Registered"): "the customer is registered",
            customer(tax_id="1234567"): "one of the Company",
            customer(tax_id="7654322"): "Address.",
        }
        fine = customer()
        not_registered = customer(nic="35202-1234567-1")
        problems = self.problems("Customers")
        for name, text in cases.items():
            self.assertIn(text, problems[name])
        self.assertFalse({self.customer, fine, not_registered} & set(problems))

    def test_tax_templates(self):
        def template(*accounts):
            return (
                frappe.get_doc(
                    doctype="Sales Taxes and Charges Template",
                    title=f"_FBR {random_string(6)}",
                    company=self.company.name,
                    taxes=[
                        {
                            "charge_type": "On Net Total",
                            "account_head": self.account(name),
                            "description": name,
                            "rate": rate,
                        }
                        for name, rate in accounts
                    ],
                )
                .insert()
                .name
            )

        # Until version 1.8 the template of Sindh charged ten rates at once.
        double = template(("Sales Service Tax 13%", 13), ("Sales Service Tax 5%", 5), ("Further Tax 4%", 4))
        fine = template(("GST 18%", 18), ("Further Tax 4%", 4), ("Federal Excise Duty (FED)", 5))
        unknown = frappe.get_doc(
            doctype="Account",
            company=self.company.name,
            account_name="_FBR Withholding of 2026",
            parent_account=self.account("Duties and Taxes"),
            account_type="Tax",
        ).insert()
        odd = frappe.get_doc(
            doctype="Item Tax Template",
            title=f"_FBR {random_string(6)}",
            company=self.company.name,
            taxes=[{"tax_type": unknown.name, "tax_rate": 1}],
        ).insert()
        problems = self.problems("Tax Templates")
        self.assertIn("FBR Tax Type", problems[odd.name])
        self.assertIn("Charges 2 sales taxes", problems[double])
        self.assertNotIn(fine, problems)
        # What the app itself creates is in order.
        self.assertEqual(set(problems), {double, odd.name})

    def test_purchase_taxes_that_nobody_would_claim(self):
        account = frappe.get_doc(
            doctype="Account",
            company=self.company.name,
            account_name="_FBR Input VAT",
            parent_account=self.account("Duties and Taxes"),
            account_type="Chargeable",
        ).insert()
        template = frappe.get_doc(
            doctype="Purchase Taxes and Charges Template",
            title=f"_FBR {random_string(6)}",
            company=self.company.name,
            taxes=[
                {
                    "category": "Total",
                    "add_deduct_tax": "Add",
                    "charge_type": "On Net Total",
                    "account_head": account.name,
                    "description": "VAT",
                    "rate": 18,
                }
            ],
        ).insert()
        self.assertIn(account.name, self.problems("Tax Templates")[template.name])
        account.custom_fbr_tax_type = "Sales Tax"
        account.save()
        self.assertEqual(self.problems("Tax Templates"), {})

    def test_tills_without_sales_tax(self):
        mode = frappe.get_doc(doctype="Mode of Payment", mode_of_payment=f"_FBR {random_string(5)}")
        mode.append("accounts", {"company": self.company.name, "default_account": self.account("Cash")})
        mode.insert()
        company = {"company": self.company.name}
        profile = frappe.get_doc(
            doctype="POS Profile",
            name=f"_FBR {random_string(5)}",
            currency="PKR",
            warehouse=frappe.db.get_value("Warehouse", {**company, "is_group": 0}),
            write_off_account=self.account("Write Off"),
            write_off_cost_center=frappe.db.get_value("Cost Center", {**company, "is_group": 0}),
            payments=[{"mode_of_payment": mode.name, "default": 1}],
            **company,
        ).insert()
        settings, field = "Accounts Settings", "add_taxes_from_item_tax_template"
        frappe.db.set_single_value(settings, field, 1)
        self.assertEqual(self.problems("Tax Templates"), {})
        frappe.db.set_single_value(settings, field, 0)
        self.assertIn("at this till", self.problems("Tax Templates")[profile.name])
        template = next(
            name
            for name in frappe.get_all("Sales Taxes and Charges Template", company, pluck="name")
            if "Punjab" in name or "PUNJAB" in name
        )
        profile.db_set("taxes_and_charges", template)
        self.assertEqual(self.problems("Tax Templates"), {})

    def test_former_rates_of_the_provinces(self):
        """What the app created before the provinces changed them."""
        account = frappe.get_doc(
            doctype="Account",
            company=self.company.name,
            account_name="Standard Sales Service Tax Sindh 13%",
            parent_account=self.account("Sindh L"),
            account_type="Tax",
        ).insert()
        items = frappe.get_doc(
            doctype="Item Tax Template",
            title=account.account_name,
            company=self.company.name,
            taxes=[{"tax_type": account.name, "tax_rate": 13}],
        ).insert()
        doctype = "Sales Taxes and Charges Template"
        filters = {"company": self.company.name, "tax_category": "CAPITAL TERRITORY"}
        template = frappe.get_doc(doctype, frappe.db.get_value(doctype, filters))
        template.taxes[0].rate = 16
        template.save()

        problems = self.problems("Tax Templates")
        self.assertEqual(set(problems), {items.name, template.name})
        self.assertIn("Sindh is 15%", problems[items.name])
        self.assertIn("Islamabad Capital Territory is 15%", problems[template.name])

    def test_nothing_to_check_is_not_the_same_as_nothing_missing(self):
        for rows, text in (([], "nothing to check"), ([(frappe._dict(name="x"), [])], "Nothing is missing")):
            with patch(f"{execute.__module__}._check_items", return_value=([], rows)):
                self.assertIn(text, execute({"check_for": "Items", "company": self.company.name})[2])
