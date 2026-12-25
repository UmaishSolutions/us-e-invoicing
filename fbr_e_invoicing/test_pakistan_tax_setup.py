from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import getdate, random_string

from fbr_e_invoicing import pakistan_tax_setup as setup
from fbr_e_invoicing.api.fbr_tax import (
    CLIMATE_LEVY,
    NEV_LEVY,
    NOT_REPORTED,
    PETROLEUM_LEVY,
    POS_FEE,
    SALES_TAX,
    SERVICE_TAX,
    classify_output_tax,
    classify_tax_account,
    get_bucket_by_name,
)
from fbr_e_invoicing.master_data import create_fixed_lists
from fbr_e_invoicing.patches.v1_17.separate_tax_on_services import execute as separate_tax_on_services
from fbr_e_invoicing.utils import read_data

CREATED = ("Account", "Item Tax Template", setup.SALES_TEMPLATE, setup.PURCHASE_TEMPLATE)


class TestPakistanTaxSetup(IntegrationTestCase):
    def setUp(self):
        super().setUp()
        frappe.db.savepoint("before_fbr_test")
        self.addCleanup(frappe.db.rollback, save_point="before_fbr_test")
        create_fixed_lists()

    def new_company(self, country="Pakistan", currency="PKR", **values):
        suffix = random_string(5).upper()
        return (
            frappe.get_doc(
                doctype="Company",
                company_name=f"_FBR {suffix}",
                abbr=suffix,
                country=country,
                default_currency=currency,
                chart_of_accounts="Standard",
                **values,
            )
            .insert()
            .name
        )

    def count(self, company):
        return {doctype: frappe.db.count(doctype, {"company": company}) for doctype in CREATED}

    def on(self, date):
        return patch.multiple(setup, nowdate=lambda: date)

    def test_new_company_gets_everything_once(self):
        company = self.new_company()
        # Each account and template that the app brings along, and no error on the way.
        for name, field, doctype in (
            ("tax_accounts", "account_name", "Account"),
            ("item_tax_templates", "title", "Item Tax Template"),
        ):
            wanted = {
                row[field]
                for row in read_data(name)
                if (row.get("parent") or doctype != "Account") and not row.get("optional")
            }
            found = set(frappe.get_all(doctype, {"company": company}, pluck=field))
            self.assertEqual(wanted - found, set())
        before = self.count(company)
        result = setup.create_missing(company)
        self.assertEqual((result["created"], result["errors"]), ({}, []))
        frappe.get_doc("Company", company).save()
        self.assertEqual(self.count(company), before)

    def test_province_templates_charge_one_sales_tax(self):
        company = self.new_company()
        for doctype in (setup.SALES_TEMPLATE, setup.PURCHASE_TEMPLATE):
            templates = frappe.get_all(doctype, {"company": company}, ["name", "tax_category"])
            by_category = {row.tax_category: row.name for row in templates if row.tax_category}
            self.assertEqual(
                set(by_category), {row["tax_category"] for row in read_data("province_tax_templates")}
            )
            for name in by_category.values():
                taxes = frappe.get_doc(doctype, name).taxes
                self.assertEqual((len(taxes), taxes[0].charge_type), (1, "On Net Total"))
                if doctype == setup.SALES_TEMPLATE:
                    self.assertEqual(classify_tax_account(taxes[0].account_head), SALES_TAX)
        sindh = frappe.db.get_value(setup.SALES_TEMPLATE, {"company": company, "tax_category": "SINDH"})
        self.assertEqual(frappe.get_doc(setup.SALES_TEMPLATE, sindh).taxes[0].rate, 15)

    def test_changes_of_the_user_stay(self):
        company = self.new_company()
        frappe.db.set_value(
            "Item Tax Template", {"company": company, "title": "Standard Sales Tax 17%"}, "disabled", 1
        )
        name = frappe.db.get_value("Item Tax Template", {"company": company, "title": "FBR Standard GST 18%"})
        frappe.delete_doc("Item Tax Template", name)
        before = self.count(company)
        # Neither saving the Company nor an update of the app brings it back.
        frappe.get_doc("Company", company).save()
        setup.set_up_new_companies()
        self.assertEqual(self.count(company), before)
        # Only somebody who asks for it.
        result = setup.create_missing(company)
        self.assertEqual((result["created"], result["errors"]), ({"Item Tax Template": 1}, []))
        self.assertTrue(
            frappe.db.get_value(
                "Item Tax Template", {"company": company, "title": "Standard Sales Tax 17%"}, "disabled"
            )
        )

    def test_nothing_is_created_in_january(self):
        """The province templates used to be named after the year and came back every January."""
        company = self.new_company()
        before = self.count(company)
        with self.on("2027-01-05"):
            setup.set_up_new_companies()
            result = setup.create_missing(company)
        self.assertEqual((result["created"], result["errors"]), ({}, []))
        self.assertEqual(self.count(company), before)

    def test_withholding_rates_continue_in_july(self):
        with self.on("2026-12-23"):
            company = self.new_company()
        name = read_data("withholding_categories")[0]["name"]
        doc = frappe.get_doc(setup.WITHHOLDING_CATEGORY, name)
        self.assertIn(company, [row.company for row in doc.accounts])
        # Whatever this site has had until now.
        rate = doc.rates[0].tax_withholding_rate
        doc.set("rates", [{**self.rate(doc, rate), "from_date": "2025-07-01", "to_date": "2026-06-30"}])
        doc.save()

        def periods():
            rows = frappe.get_doc(setup.WITHHOLDING_CATEGORY, name).rates
            return [(str(row.from_date), str(row.to_date), row.tax_withholding_rate) for row in rows]

        for date, years in (("2026-06-30", 1), ("2026-07-01", 2), ("2027-06-30", 2), ("2027-08-01", 3)):
            with self.on(date):
                setup.extend_withholding_rates()
                setup.extend_withholding_rates()
            self.assertEqual(len(periods()), years, date)
        self.assertEqual(
            periods(),
            [
                ("2025-07-01", "2026-06-30", rate),
                ("2026-07-01", "2027-06-30", rate),
                ("2027-07-01", "2028-06-30", rate),
            ],
        )

    def rate(self, doc, rate):
        return {"tax_withholding_group": doc.rates[0].tax_withholding_group, "tax_withholding_rate": rate}

    def test_tax_year(self):
        for date, start in (
            ("2026-06-30", "2025-07-01"),
            ("2026-07-01", "2026-07-01"),
            ("2027-01-01", "2026-07-01"),
        ):
            self.assertEqual(setup._get_tax_year(date)[0], getdate(start))

    def test_other_countries_are_left_alone(self):
        company = self.new_company(country="Germany", currency="EUR")
        self.assertFalse(
            frappe.db.exists("Item Tax Template", {"company": company, "title": "FBR Standard GST 18%"})
        )
        self.assertRaisesRegex(
            frappe.ValidationError, "not a Company in Pakistan", setup.create_missing, company
        )

    def test_kinds_of_sales_tax(self):
        """Services are taxed by the provinces, in Islamabad by FBR."""
        for name, account_type, bucket in (
            ("GST 18%", "Tax", SALES_TAX),
            ("Sales Tax on Services Punjab", "Tax", SERVICE_TAX),
            ("SRB 15%", "Tax", SERVICE_TAX),
            ("PST on Services", "", NOT_REPORTED),
            ("Islamabad Capital Territory Sales Service Tax", "Tax", SALES_TAX),
            ("ICT Sales Tax on Services", "Tax", SALES_TAX),
            ("Customs Duty", "Tax", NOT_REPORTED),
            ("Export Development Cess", "Tax", NOT_REPORTED),
            ("Advance Tax 148", "Tax", NOT_REPORTED),
            ("Sales Tax on Customs Duty", "Tax", SALES_TAX),
            ("POS Service Fee", "Tax", NOT_REPORTED),
            # Those of FBR have a row of their own in the return, others have none.
            ("Petroleum Levy", "Tax", NOT_REPORTED),
            ("Export Levy", "Tax", NOT_REPORTED),
        ):
            self.assertEqual(get_bucket_by_name(name, account_type), bucket, name)
        # On a sale it is what the shop collects for FBR, and no sales tax on a service.
        for name in ("POS Service Fee", "FBR POS Fee - 1", "FBR Service Fee"):
            self.assertEqual(get_bucket_by_name(name, "Tax", on_sales=True), POS_FEE, name)
        self.assertEqual(get_bucket_by_name("Service Fee Tax", "Tax", on_sales=True), SERVICE_TAX)
        for name, bucket in (
            ("Petroleum Development Levy", PETROLEUM_LEVY),
            ("PDL on Diesel", PETROLEUM_LEVY),
            ("Climate Support Levy", CLIMATE_LEVY),
            ("NEV Adoption Levy", NEV_LEVY),
            ("Export Levy", NOT_REPORTED),
            ("Sales Tax on Levy", SALES_TAX),
        ):
            for account_type in ("Tax", "Chargeable"):
                self.assertEqual(get_bucket_by_name(name, account_type, on_sales=True), bucket, name)

    def test_upgrade_keeps_the_tax_of_the_provinces_apart(self):
        company = self.new_company()

        def new_account(name):
            parent = {"company": company, "account_name": "Duties and Taxes"}
            return frappe.get_doc(
                doctype="Account",
                company=company,
                account_name=name,
                parent_account=frappe.db.get_value("Account", parent),
                account_type="Tax",
                custom_fbr_tax_type=SALES_TAX,
            ).insert()

        province, goods = new_account("Sales Tax on Services of Punjab"), new_account("GST on Goods")
        separate_tax_on_services()
        frappe.clear_document_cache("Account", province.name)
        self.assertEqual(classify_output_tax(province.name), SERVICE_TAX)
        # FBR's interface has one field for both.
        self.assertEqual(classify_tax_account(province.name), SALES_TAX)
        self.assertEqual(classify_output_tax(goods.name), SALES_TAX)

    def test_ledger_with_the_name_of_a_group(self):
        """An account that somebody has made stays, and the others go beside it."""
        company = self.new_company()
        rows = {row["key"]: row for row in read_data("tax_accounts")}
        group = next(row for row in rows.values() if row.get("is_group") and row["parent"])
        ledger = next(row for row in rows.values() if row["parent"] == group["key"])
        filters = {"company": company, "account_name": group["account_name"], "root_type": group["root_type"]}
        name, parent = frappe.db.get_value("Account", filters, ["name", "parent_account"])
        for account in frappe.get_all("Account", {"parent_account": name}, pluck="name"):
            frappe.db.delete("Account", {"name": account})
        frappe.db.set_value("Account", name, "is_group", 0)
        account = setup.get_or_create_account(company, ledger["key"])
        self.assertEqual(frappe.db.get_value("Account", account, "parent_account"), parent)

    def test_one_failure_does_not_stop_the_rest(self):
        company = self.new_company()
        templates = frappe.get_all("Item Tax Template", {"company": company}, pluck="name")
        for name in templates[:3]:
            frappe.delete_doc("Item Tax Template", name)
        validate = "erpnext.accounts.doctype.item_tax_template.item_tax_template.ItemTaxTemplate.validate"
        with patch(validate, side_effect=[frappe.ValidationError("no"), None, None]):
            result = setup.create_missing(company)
        self.assertEqual((result["created"], len(result["errors"])), ({"Item Tax Template": 2}, 1))
        self.assertIn(company, result["errors"][0])
