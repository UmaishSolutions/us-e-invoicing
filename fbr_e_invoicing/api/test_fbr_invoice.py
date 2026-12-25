from unittest.mock import patch

import frappe
import requests
from erpnext.controllers.sales_and_purchase_return import make_return_doc
from frappe.desk.query_report import run
from frappe.utils import add_days, nowdate, random_string

from fbr_e_invoicing.api import fbr_queue
from fbr_e_invoicing.api.build_fbr_payload import build_invoice_payload
from fbr_e_invoicing.api.fbr_dashboard import get_open_invoices
from fbr_e_invoicing.api.fbr_print import get_fbr_print_data
from fbr_e_invoicing.api.fbr_print_formats import get_tills_without_qr_code
from fbr_e_invoicing.api.fbr_rejection import correct_rejected_invoices
from fbr_e_invoicing.api.fbr_retail_price import is_offered
from fbr_e_invoicing.api.fbr_return import get_pos_fees
from fbr_e_invoicing.api.fbr_setup import has_print_formats
from fbr_e_invoicing.api.fbr_status import get_draft_state, get_fbr_status
from fbr_e_invoicing.api.fbr_taxpayer import ACTIVE, INACTIVE, NOT_REGISTERED, STATUS_FIELD
from fbr_e_invoicing.api.fbr_test_case import STANDARD, FBRTestCase, fbr_answer
from fbr_e_invoicing.api.fbr_validation import (
    BY_PROVINCE,
    get_further_tax_row,
    get_messages,
    get_pos_fee_row,
    get_province_taxes,
    validate_before_submit,
    validate_fbr_document,
)
from fbr_e_invoicing.patches.v1_8.mark_invoices_without_value import execute as mark_old_invoices


class TestDiscounts(FBRTestCase):
    """Every tax invoice has to show the total discount (rule 150R, Sales Tax Rules 2006)."""

    def discounted(self, rate, price_list_rate=1000, **values):
        row = {"item_code": self.item, "qty": 2, "rate": rate, "price_list_rate": price_list_rate}
        return self.invoice(items=[{**row, "item_tax_template": self.template()}], **values)

    def assert_discount(self, doc, discount, value):
        item = build_invoice_payload(doc)["items"][0]
        self.assertEqual((item["discount"], item["valueSalesExcludingST"]), (discount, value))

    def test_on_items_and_on_the_whole_invoice(self):
        self.assert_discount(self.discounted(900), 200, 1800)
        for basis in ("Net Total", "Grand Total"):
            ten_percent = {"apply_discount_on": basis, "additional_discount_percentage": 10}
            self.assert_discount(self.discounted(1000, **ten_percent), 200, 1800)
            doc = self.discounted(900, **ten_percent)
            self.assert_discount(doc, 380, 1620)
        self.assertIn(">380.00<", frappe.get_print(doc.doctype, doc.name, "FBR Sales Invoice"))

    def test_without_the_tax_in_the_price(self):
        doc = self.discounted(1062, 1180, additional_discount_percentage=10, apply_discount_on="Net Total")
        doc.taxes[0].included_in_print_rate = 1
        doc.save()
        self.assert_discount(doc, 380, 1620)

    def test_price_above_the_price_list_is_none(self):
        doc = self.discounted(1200)
        # As ERPNext 16.0 stores it.
        doc.items[0].discount_amount = -200
        self.assert_discount(doc, 0, 2400)

    def test_returns(self):
        self.set_company(custom_fbr_return_posting="Post as Credit Note")
        doc = self.discounted(
            900, submit=True, additional_discount_percentage=10, apply_discount_on="Net Total"
        )
        self.assert_discount(make_return_doc(doc.doctype, doc.name).insert(), 380, 1620)


class TestFreeGoods(FBRTestCase):
    """FBR refuses items without a value."""

    def rows(self, *rows):
        """(Item, quantity, rate) of each row."""
        template = self.template()
        return [
            {
                "item_code": item,
                "qty": qty,
                "rate": rate,
                "price_list_rate": rate,
                "item_tax_template": template,
            }
            for item, qty, rate in rows
        ]

    def gift(self, sale_type=None, **values):
        """Nobody has entered the FBR details of what is only given away."""
        return self._item(f"_FBR Gift {random_string(5)}", sale_type, **{"custom_hs_code": None, **values})

    def test_more_of_the_same_goes_along_with_it(self):
        doc = self.invoice(items=self.rows((self.item, 1, 0), (self.item, 2, 100), (self.item, 1, 50)))
        items = build_invoice_payload(doc)["items"]
        self.assertEqual(
            [(row["quantity"], row["valueSalesExcludingST"], row["salesTaxApplicable"]) for row in items],
            [(3, 200, 36), (1, 50, 9)],
        )
        self.assertEqual(
            validate_fbr_document(doc.doctype, doc.name), {"valid": True, "errors": [], "warnings": []}
        )
        self.assertNotIn("Free of charge", frappe.get_print(doc.doctype, doc.name, "FBR Sales Invoice"))

    def test_a_full_discount_does_not_include_the_tax(self):
        rows = self.rows((self.item, 1, 118), (self.item, 1, 0))
        rows[1]["price_list_rate"], rows[1]["discount_percentage"] = 118, 100
        doc = self.invoice(items=rows)
        doc.taxes[0].included_in_print_rate = 1
        doc.save()
        item = build_invoice_payload(doc)["items"][0]
        self.assertEqual((item["quantity"], item["valueSalesExcludingST"], item["discount"]), (2, 100, 100))

    def test_other_gifts_are_only_printed(self):
        gift = self.gift()
        doc = self.invoice(items=self.rows((gift, 2, 0), (self.item, 1, 100)), submit=True)
        payload = build_invoice_payload(doc)
        self.assertEqual([row["quantity"] for row in payload["items"]], [1])
        result = validate_fbr_document(doc.doctype, doc.name)
        self.assertTrue(result["valid"], result["errors"])
        self.assertIn(f"row 1 ({gift})", result["warnings"][0])
        self.send_and_print(doc, gift)

        # FBR counts what it got, people count the rows of the invoice.
        doc = self.invoice(items=self.rows((gift, 2, 0), (self.item, 1, 100)), submit=True)
        row = {"itemSNo": "1", "status": "Invalid", "errorCode": "0052", "error": "Bad HS Code"}
        body = {"validationResponse": {"status": "Invalid", "invoiceStatuses": [row]}}
        self.process(doc, fbr_answer(body=body))
        doc.run_method("onload")
        self.assertEqual(doc.get_onload().get("fbr")["messages"][0]["item"], 2)

    def send_and_print(self, doc, gift):
        self.process(doc, fbr_answer())
        self.assertEqual(doc.custom_fbr_status, "Valid")
        page = frappe.get_print(doc.doctype, doc.name, "FBR Sales Invoice")
        for text in (gift, "Free of charge"):
            self.assertIn(text, page)

    def test_nothing_has_a_value(self):
        self.set_company(custom_fbr_sales_invoice_posting="Automatic")
        doc = self.invoice(items=self.rows((self.gift(), 1, 0)))
        doc.run_method("onload")
        self.assertIn("Nothing on this invoice", doc.get_onload().get("fbr")["not_reportable_reason"])
        doc.submit()
        self.assertEqual((doc.custom_fbr_status, get_fbr_status(doc)), ("No Value", "No Value"))
        self.assertFalse(self.queue_item(doc))
        self.assertEqual(get_open_invoices(self.company.name), [])
        with self.assertRaisesRegex(frappe.ValidationError, "Nothing on this invoice"):
            fbr_queue.post_invoice_to_fbr(doc.doctype, doc.name)
        frappe.get_print(doc.doctype, doc.name, "FBR Sales Invoice")

    def test_old_invoices_without_a_value(self):
        """Before version 1.8 they were sent like all others, and refused."""
        self.set_company(custom_fbr_reporting_since=nowdate())
        gift = self.invoice(items=self.rows((self.gift(), 1, 0)), submit=True)
        sale = self.invoice(submit=True)
        gift.db_set("custom_fbr_status", "Invalid")
        for doc in (gift, sale):
            frappe.get_doc(
                doctype="FBR Queue",
                document_type=doc.doctype,
                document_name=doc.name,
                company=doc.company,
                status="Failed",
            ).insert()
        mark_old_invoices()
        gift.reload()
        sale.reload()
        self.assertEqual((gift.custom_fbr_status, sale.custom_fbr_status), ("No Value", None))
        self.assertFalse(self.queue_item(gift))
        self.assertTrue(self.queue_item(sale))
        self.assertEqual([row.name for row in get_open_invoices(self.company.name)], [sale.name])

    def test_what_fbr_would_refuse(self):
        soap = self.gift("3rd Schedule Goods", custom_hs_code="0101.2100", custom_fbr_retail_price=120)
        rows = self.rows((self.item, 1, 100), (soap, 1, 0))
        doc = self.invoice(items=rows)
        errors = validate_fbr_document(doc.doctype, doc.name)["errors"]
        self.assertTrue(
            any("Row 2: FBR accepts no items without a value" in error for error in errors), errors
        )

        frappe.db.set_single_value("Selling Settings", "allow_negative_rates_for_items", 1)
        doc = self.invoice(items=self.rows((self.item, 1, 100), (self.item, 1, -20)))
        errors = validate_fbr_document(doc.doctype, doc.name)["errors"]
        self.assertEqual(
            errors, ["Row 2: The value is negative. Enter a discount as a discount, not as an item"]
        )

    def test_the_same_message_is_shown_once(self):
        customer = self._party("Customer", f"_FBR Walk-in {random_string(5)}")
        doc = self.invoice(customer=customer, items=self.rows((self.item, 1, 100), (self.item, 2, 100)))
        payload = build_invoice_payload(doc)
        self.assertEqual(
            (payload["buyerAddress"], payload["buyerRegistrationType"]), ("SINDH", "Unregistered")
        )
        self.assertEqual(
            validate_fbr_document(doc.doctype, doc.name)["warnings"],
            [
                "The customer has no address, so FBR gets the province instead",
                "Rows 1, 2: Further Tax is usually charged to unregistered buyers",
            ],
        )
        # A registered buyer has one.
        frappe.db.set_value("Customer", customer, "tax_id", "7654321")
        self.assertEqual(validate_fbr_document(doc.doctype, doc.name)["errors"], ["Buyer address is missing"])


class TestTaxesOnInvoices(FBRTestCase):
    def test_add_further_tax(self):
        """What the button on a draft does."""
        customer = self._party("Customer", f"_FBR Walk-in {random_string(5)}")
        doc = self.invoice(customer=customer, items=[{"item_code": self.item, "qty": 1, "rate": 100}])
        self.assertTrue(get_draft_state(doc)["further_tax_missing"])
        row = get_further_tax_row(self.company.name)
        self.assertEqual((row["account_head"], row["rate"]), (self.account("Further Tax 4%"), 4))
        doc.append("taxes", row)
        doc.save()
        self.assertFalse(get_draft_state(doc)["further_tax_missing"])
        self.assertEqual(build_invoice_payload(doc)["items"][0]["furtherTax"], 4)
        # A registered customer owes it when FBR does not have the customer on its list.
        doc = self.invoice(items=[{"item_code": self.item, "qty": 1, "rate": 100}])
        for status, missing in ((None, False), (ACTIVE, False), (INACTIVE, True), (NOT_REGISTERED, True)):
            frappe.db.set_value("Customer", self.customer, STATUS_FIELD, status)
            self.assertEqual(get_draft_state(doc)["further_tax_missing"], missing)
        frappe.db.set_value("Account", self.account("Further Tax 4%"), "disabled", 1)
        self.assertRaises(frappe.ValidationError, get_further_tax_row, self.company.name)

    def item_with_template(self, title, sale_type="Goods at Reduced Rate", **values):
        return self._item(
            f"_FBR {title} {random_string(5)}",
            sale_type,
            taxes=[{"item_tax_template": self.template(title), **values}],
        )

    def template_with_rate(self, rate):
        return (
            frappe.get_doc(
                doctype="Item Tax Template",
                title=f"_FBR {rate}% {random_string(5)}",
                company=self.company.name,
                taxes=[{"tax_type": self.account("GST 18%"), "tax_rate": rate}],
            )
            .insert()
            .name
        )

    def test_items_bring_their_own_taxes(self):
        # The invoice names neither a template nor a taxes table, as on the POS screen.
        doc = self.invoice(
            items=[
                {"item_code": self.item_with_template("Standard Sales Tax 17%"), "qty": 1, "rate": 1000},
                {"item_code": self.item_with_template("FBR Standard GST 18%"), "qty": 1, "rate": 1000},
            ],
            taxes=(),
        )
        self.assertEqual((doc.custom_fbr_buyer_province, doc.tax_category or ""), ("SINDH", ""))
        for _save in range(2):
            doc.save()
            # Each item is only charged with its own tax, however often the invoice is saved.
            self.assertEqual(doc.grand_total, 2350)
            self.assertEqual([row.custom_tax_rate for row in doc.items], [17, 18])
            self.assertEqual([row.custom_tax_amount for row in doc.items], [170, 180])
        rows = build_invoice_payload(doc)["items"]
        self.assertEqual(
            [(row["rate"], row["salesTaxApplicable"]) for row in rows], [("17%", 170), ("18%", 180)]
        )
        self.assertTrue(validate_fbr_document(doc.doctype, doc.name)["valid"])

    def test_zero_rated_beside_standard_rate(self):
        doc = self.invoice(
            items=[
                {
                    "item_code": self._item(f"_FBR Zero {random_string(5)}", "Goods at zero-rate"),
                    "qty": 1,
                    "rate": 500,
                    "item_tax_template": self.template_with_rate(0),
                },
                {"item_code": self.item, "qty": 1, "rate": 1000, "item_tax_template": self.template()},
            ],
            taxes=(("GST 18%", 0),),
        )
        doc.save()
        self.assertEqual((doc.grand_total, doc.total_taxes_and_charges), (1680, 180))
        rows = build_invoice_payload(doc)["items"]
        self.assertEqual(
            [(row["rate"], row["salesTaxApplicable"]) for row in rows], [("0%", 0), ("18%", 180)]
        )

    def test_tax_can_come_from_the_taxes_table(self):
        doc = self.invoice(items=[{"item_code": self.item, "qty": 1, "rate": 1000}])
        result = validate_fbr_document(doc.doctype, doc.name)
        self.assertTrue(result["valid"], result["errors"])
        self.assertEqual(build_invoice_payload(doc)["items"][0]["rate"], "18%")

        doc.set("taxes", [])
        doc.save()
        self.assertIn("No sales tax in row 1", validate_fbr_document(doc.doctype, doc.name)["errors"][0])
        for sale_type in ("Exempt goods", "Goods at zero-rate"):
            doc.items[0].custom_sale_type = sale_type
            doc.save()
            result = validate_fbr_document(doc.doctype, doc.name)
            self.assertTrue(result["valid"], result["errors"])

    def test_tax_that_is_not_charged(self):
        """ERPNext does not add the taxes of the templates to invoices of every origin."""
        doc = self.invoice()
        doc.set("taxes", [])
        frappe.db.set_single_value("Accounts Settings", "add_taxes_from_item_tax_template", 0)
        doc.save()
        self.assertFalse(doc.taxes)
        errors = " ".join(validate_fbr_document(doc.doctype, doc.name)["errors"])
        self.assertIn("Sales tax is not charged in row 1", errors)
        # A till can do nothing about it, and the sale must go on.
        doc.is_created_using_pos = 1
        errors, warnings = get_messages(doc)
        self.assertEqual(errors, [])
        self.assertIn("Sales tax is not charged", " ".join(warnings))

    def test_rate_and_sro_of_a_single_row(self):
        """The same goods are sold at a reduced rate to some buyers only."""
        reduced = self._item(
            f"_FBR Reduced {random_string(5)}",
            "Goods at Reduced Rate",
            custom_fbr_rate="5%",
            custom_fbr_sro_schedule_no="EIGHTH SCHEDULE Table 1",
            custom_fbr_sro_item_serial_no="70",
        )

        def details(**values):
            item_code = values.pop("item_code", reduced)
            row = {"item_code": item_code, "qty": 1, "rate": 100, "item_tax_template": self.template()}
            item = build_invoice_payload(self.invoice(items=[{**row, **values}]))["items"][0]
            return item["rate"], item["sroScheduleNo"], item["sroItemSerialNo"]

        self.assertEqual(details(), ("5%", "EIGHTH SCHEDULE Table 1", "70"))
        own = {"custom_fbr_sro_schedule_no": "SRO 297(I)/2023", "custom_fbr_sro_item_serial_no": "12"}
        self.assertEqual(details(**own), ("18%", "SRO 297(I)/2023", "12"))
        self.assertEqual(details(item_code=self.item, **own), ("18%", "SRO 297(I)/2023", "12"))
        # At the standard rate there is no SRO.
        self.assertEqual(details(custom_sale_type=STANDARD), ("18%", "", ""))

    def test_what_is_missing_is_named(self):
        self.set_company(custom_province="")
        item = self._item(f"_FBR Bare {random_string(5)}", None, custom_hs_code=None)
        customer = self._party("Customer", f"_FBR Bare {random_string(5)}", custom_province=None)
        doc = self.invoice(
            customer=customer, custom_province="", items=[{"item_code": item, "qty": 1, "rate": 1}], taxes=()
        )
        errors = " ".join(validate_fbr_document(doc.doctype, doc.name)["errors"])
        for text in ("Seller Province", "Buyer Province", "HS Code", "Sale Type", "No sales tax", item):
            self.assertIn(text, errors)
        self.assertRaisesRegex(frappe.ValidationError, "HS Code is missing", doc.submit)

        # Other Companies are left alone.
        self.set_company(custom_fbr_enabled=0)
        doc.reload()
        doc.submit()

    def test_the_page_is_wide_enough_for_every_tax(self):
        """One more tax gets a column. More of them stand below the description."""

        def print_with(*taxes):
            doc = self.invoice(taxes=(("GST 18%", 18), *taxes))
            return frappe.get_print(doc.doctype, doc.name, "FBR Sales Invoice")

        page = print_with(("Further Tax 4%", 4))
        self.assertIn(">Further Tax</th>", page)
        page = print_with(("Further Tax 4%", 4), ("Federal Excise Duty (FED)", 5))
        self.assertNotIn(">Further Tax</th>", page)
        for text in ("Further Tax: 8.00", "FED: 10.00"):
            self.assertIn(text, page)


class TestBuyerProvince(FBRTestCase):
    def test_follows_the_customer(self):
        doc = self.invoice()
        self.assertEqual(doc.custom_fbr_buyer_province, "SINDH")
        other = self._party("Customer", f"_FBR {random_string(5)}", custom_province="BALOCHISTAN")
        doc.update({"customer": other, "customer_address": ""})
        doc.save()
        self.assertEqual(doc.custom_fbr_buyer_province, "BALOCHISTAN")
        # A province entered for this invoice stays.
        doc.custom_fbr_buyer_province = "PUNJAB"
        doc.save()
        doc.remarks = "changed"
        doc.save()
        self.assertEqual(doc.custom_fbr_buyer_province, "PUNJAB")
        self.assertEqual(build_invoice_payload(doc)["buyerProvince"], "PUNJAB")

    def test_province_chooses_the_taxes_if_the_company_wants_that(self):
        self.assertFalse(self.invoice().tax_category)
        self.set_company(custom_fbr_sales_taxes=BY_PROVINCE)
        doc = self.invoice()
        self.assertEqual((doc.tax_category, doc.custom_fbr_buyer_province), ("SINDH", "SINDH"))
        # A Tax Category chosen on the invoice wins, and one that is no province says nothing.
        doc = self.invoice(tax_category="PUNJAB")
        self.assertEqual((doc.tax_category, doc.custom_fbr_buyer_province), ("PUNJAB", "PUNJAB"))
        category = frappe.get_doc(doctype="Tax Category", title=f"_FBR {random_string(5)}").insert().name
        doc = self.invoice(tax_category=category)
        self.assertEqual((doc.tax_category, doc.custom_fbr_buyer_province), (category, "SINDH"))

    def test_services_are_taxed_by_province(self):
        name = self.company.name
        self.assertEqual(get_province_taxes(name, "SINDH"), {})
        self.set_company(custom_fbr_sales_taxes=BY_PROVINCE)
        template = get_province_taxes(name, "SINDH")["taxes_and_charges"]
        self.assertNotIn(get_province_taxes(name, "PUNJAB")["taxes_and_charges"], (template, None))
        self.assertIsNone(get_province_taxes(name, "GILGIT BALTISTAN")["taxes_and_charges"])
        with self.set_user(self.user()):
            self.assertRaises(frappe.PermissionError, get_province_taxes, name, "SINDH")

        # The form fills in the taxes. An invoice from another system gets them on saving.
        items = [
            {
                "item_code": self._item(f"_FBR Service {random_string(5)}", "Services"),
                "qty": 1,
                "rate": 1000,
            }
        ]
        doc = self.invoice(items=items, taxes=())
        self.assertEqual((doc.tax_category, doc.taxes_and_charges), ("SINDH", template))
        self.assertEqual((doc.total_taxes_and_charges, doc.items[0].custom_tax_rate), (150, 15))
        self.assertEqual(build_invoice_payload(doc)["items"][0]["rate"], "15%")
        doc.save()
        self.assertEqual((len(doc.taxes), doc.grand_total), (1, 1150))
        # Taxes that are there already are not touched.
        doc = self.invoice(items=items)
        self.assertEqual((doc.taxes_and_charges or "", doc.total_taxes_and_charges), ("", 180))

    def test_invoices_from_before_have_it_in_their_tax_category(self):
        doc = self.invoice(submit=True)
        frappe.db.set_value(
            doc.doctype, doc.name, {"custom_fbr_buyer_province": None, "tax_category": "KHYBER PAKHTUNKHWA"}
        )
        doc.reload()
        self.assertEqual(build_invoice_payload(doc)["buyerProvince"], "KHYBER PAKHTUNKHWA")


class TestFormOfADraft(FBRTestCase):
    def state(self, doc):
        doc.run_method("onload")
        return doc.get_onload().get("fbr")

    def test_shows_what_fbr_would_reject(self):
        doc = self.invoice()
        state = self.state(doc)
        self.assertTrue(state["draft"] and state["wanted"])
        self.assertEqual((state["errors"], state["not_reportable_reason"]), ([], ""))
        doc.items[0].custom_hs_code = None
        self.assertIn("HS Code is missing", self.state(doc)["errors"][0])

        doc.custom_submit_to_fbr = 0
        state = self.state(doc)
        self.assertEqual((state["wanted"], state["errors"]), (False, []))
        doc.update({"custom_submit_to_fbr": 1, "is_opening": "Yes"})
        self.assertIn("Opening invoices", self.state(doc)["not_reportable_reason"])

    def test_always_opens(self):
        doc = self.invoice()
        with patch("fbr_e_invoicing.api.fbr_validation.get_messages", side_effect=Exception("boom")):
            self.assertIsNone(self.state(doc))
        self.set_company(custom_fbr_enabled=0)
        self.assertIsNone(self.state(doc))


class TestPOS(FBRTestCase):
    def setUp(self):
        super().setUp()
        frappe.db.set_single_value("POS Settings", "invoice_type", "POS Invoice")
        company, cash = self.company.name, self.account("Cash")
        mode = frappe.get_doc(
            doctype="Mode of Payment", mode_of_payment=f"_FBR {random_string(5)}", type="Cash"
        )
        mode.append("accounts", {"company": company, "default_account": cash})
        mode.insert()
        cost_center = frappe.db.get_value("Cost Center", {"company": company, "is_group": 0})
        price_list = frappe.get_doc(
            doctype="Price List", price_list_name=f"_FBR {random_string(5)}", selling=1, currency="PKR"
        ).insert()
        self.profile = frappe.get_doc(
            doctype="POS Profile",
            name=f"_FBR {random_string(5)}",
            company=company,
            currency="PKR",
            warehouse=frappe.db.get_value("Warehouse", {"company": company, "is_group": 0}),
            selling_price_list=price_list.name,
            write_off_account=self.account("Write Off"),
            write_off_cost_center=cost_center,
            payments=[{"mode_of_payment": mode.name, "default": 1}],
        ).insert()
        self.mode = mode.name
        # Whoever runs the tests may have a shift open on this site.
        frappe.db.set_value("POS Opening Entry", {"status": "Open"}, "status", "Closed")
        self.opening = frappe.get_doc(
            doctype="POS Opening Entry",
            period_start_date=f"{nowdate()} 00:00:01",
            company=company,
            pos_profile=self.profile.name,
            user=frappe.session.user,
            balance_details=[{"mode_of_payment": self.mode, "opening_amount": 0}],
        ).insert()
        self.opening.submit()

    def sale(self, qty=1, submit=True, **values):
        doc = frappe.get_doc(
            {
                "doctype": "POS Invoice",
                "company": self.company.name,
                "customer": self.customer,
                "pos_profile": self.profile.name,
                "is_pos": 1,
                "currency": "PKR",
                "custom_province": "PUNJAB",
                "items": [
                    {
                        "item_code": self.item,
                        "qty": qty,
                        "rate": 100,
                        "item_tax_template": self.template(),
                    }
                ],
                "taxes": [
                    {
                        "charge_type": "On Net Total",
                        "account_head": self.account("GST 18%"),
                        "description": "GST",
                        "rate": 18,
                    }
                ],
                "payments": [{"mode_of_payment": self.mode, "amount": 118 * qty}],
                **values,
            }
        )
        doc.insert()
        if submit:
            doc.submit()
        return doc

    def test_every_sale_is_reported(self):
        doc = self.sale()
        self.assertEqual((doc.grand_total, doc.custom_fbr_buyer_province), (118, "SINDH"))
        self.assertEqual(self.queue_item(doc).status, "Pending")
        self.send(doc, fbr_answer())
        self.assertEqual((doc.custom_fbr_status, doc.custom_fbr_invoice_number), ("Valid", "7654321DI1"))
        page = frappe.get_print(doc.doctype, doc.name, "FBR POS Invoice", no_letterhead=1)
        for text in ("7654321DI1", "data:image/png;base64", "18.00", "118.00"):
            self.assertIn(text, page)

    def test_a_cashier_is_left_alone(self):
        customer = self._party("Customer", f"_FBR Walk-in {random_string(5)}")
        doc = self.sale(customer=customer, submit=False)
        frappe.clear_messages()
        doc.submit()
        self.assertEqual((self.queue_item(doc).status, frappe.get_message_log()), ("Pending", []))
        page = frappe.get_print(doc.doctype, doc.name, "FBR POS Invoice", no_letterhead=1)
        self.assertEqual(page.count("SINDH"), 1)
        # The POS screen may also create Sales Invoices.
        for created_using_pos in (1, 0):
            doc = self.invoice(customer=customer)
            doc.is_created_using_pos = created_using_pos
            frappe.clear_messages()
            validate_before_submit(doc)
            self.assertEqual(len(frappe.get_message_log()), 1 - created_using_pos)
        # What FBR would reject still stops the sale.
        frappe.db.set_value("Item", self.item, "custom_hs_code", None)
        self.assertRaisesRegex(frappe.ValidationError, "HS Code is missing", self.sale, customer=customer)

    def print_receipt(self, doc, answer=None):
        """What the till does right after the sale. Returns how often the page had to wait."""

        def answer_meanwhile(seconds):
            self.send(frappe.get_doc(doc.doctype, doc.name), answer)

        with (
            patch.object(frappe.local, "request", frappe._dict(path="/printview"), create=True),
            patch.dict(frappe.local.form_dict, doctype=doc.doctype, name=doc.name),
            # In real life another process saves the answer.
            patch.object(frappe.db, "rollback"),
            patch("fbr_e_invoicing.api.fbr_print.sleep", side_effect=answer_meanwhile) as sleep,
        ):
            for hook in frappe.get_hooks("before_request", app_name="fbr_e_invoicing"):
                frappe.call(hook)
        return sleep.call_count

    def test_receipt_waits_for_the_answer(self):
        doc = self.sale()
        self.assertEqual(self.print_receipt(doc, fbr_answer()), 1)
        page = frappe.get_print(doc.doctype, doc.name, "FBR POS Invoice", no_letterhead=1)
        self.assertIn("7654321DI1", page)
        self.assertNotIn("OFFLINE", page)
        self.assertEqual(self.print_receipt(doc), 0)

        # FBR cannot be reached: the customer does not have to wait.
        other = self.sale()
        self.send(other, requests.exceptions.ConnectTimeout("no route to FBR"))
        self.assertEqual(self.print_receipt(other), 0)
        page = frappe.get_print(other.doctype, other.name, "FBR POS Invoice", no_letterhead=1)
        self.assertIn("OFFLINE", page)
        # Nor for the next sale, as long as the queue pauses.
        self.assertEqual(self.print_receipt(self.sale()), 0)

    def test_receipts_without_the_qr_code_are_pointed_out(self):
        company, profile = self.company.name, self.profile.name
        self.set_default_print_format("Sales Invoice", "FBR Sales Invoice")
        self.set_default_print_format("POS Invoice", "")
        self.assertEqual([till.name for till in get_tills_without_qr_code(company)], [profile])
        self.assertFalse(has_print_formats(company))
        frappe.db.set_value("POS Profile", profile, "print_format", "FBR Receipt")
        self.assertEqual(get_tills_without_qr_code(company), [])
        self.assertTrue(has_print_formats(company))

    def test_only_who_may_print_the_receipt_waits(self):
        doc = self.sale()
        with self.set_user("Guest"):
            self.assertEqual(self.print_receipt(doc, fbr_answer()), 0)

    def test_rejected_sale_can_be_corrected_after_the_shift(self):
        from erpnext.accounts.doctype.pos_closing_entry.pos_closing_entry import (
            make_closing_entry_from_opening,
        )

        doc = self.sale()
        self.send(doc, fbr_answer("Invalid"))
        make_closing_entry_from_opening(self.opening).insert().submit()
        if not frappe.db.exists("HS Code", "0101.2900"):
            frappe.get_doc(doctype="HS Code", code_number="0101.2900").insert()
        frappe.db.set_value("Item", self.item, "custom_hs_code", "0101.2900")
        self.assertEqual(correct_rejected_invoices(self.item)["queued"], [doc.name])
        post = self.send(doc, fbr_answer())
        self.assertEqual(post.call_args.kwargs["json"]["items"][0]["hsCode"], "0101.2900")
        self.assertEqual(doc.custom_fbr_status, "Valid")

    def test_returns_of_the_till(self):
        doc = self.sale()
        self.send(doc, fbr_answer())
        self.set_company(custom_fbr_return_posting="Post as Debit Note")
        note = make_return_doc(doc.doctype, doc.name)
        note.insert().submit()
        # The till has no place to enter a reason.
        self.assertEqual(note.custom_fbr_note_reason, "Return of goods")
        post = self.send(note, fbr_answer(number="7654321DI2"))
        payload = post.call_args.kwargs["json"]
        self.assertEqual((payload["invoiceType"], payload["invoiceRefNo"]), ("Debit Note", "7654321DI1"))

    def test_goods_of_the_3rd_schedule(self):
        """The accounts get the sales tax on the retail price, just as the customers paid it."""
        from erpnext.accounts.doctype.pos_closing_entry.pos_closing_entry import (
            make_closing_entry_from_opening,
        )

        if not is_offered():
            self.skipTest("needs ERPNext 16.33")
        soap = self._item(f"_FBR Soap {random_string(5)}", "3rd Schedule Goods", custom_fbr_retail_price=100)
        row = {"item_code": soap, "qty": 2, "rate": 80, "item_tax_template": self.template()}
        doc = self.sale(items=[row], payments=[{"mode_of_payment": self.mode, "amount": 196}])
        self.assertEqual((doc.total_taxes_and_charges, doc.grand_total), (36, 196))
        page = frappe.get_print(doc.doctype, doc.name, "FBR POS Invoice", no_letterhead=1)
        self.assertRegex(page, r"Retail / notified value: 200\.00")
        page = frappe.get_print(doc.doctype, doc.name, "FBR Receipt", no_letterhead=1)
        for text in ("Retail / notified value: 200.00", "Sales Tax 18%: 36.00", "196.00", self.mode):
            self.assertIn(text, page)
        note = make_return_doc(doc.doctype, doc.name)
        note.items[0].qty = -1
        note.payments[0].amount = -98
        note.insert().submit()
        self.assertEqual((note.total_taxes_and_charges, note.grand_total), (-18, -98))
        other = self.sale()

        make_closing_entry_from_opening(self.opening).insert().submit()
        # ERPNext decides which of them share an invoice.
        names = {
            frappe.db.get_value("POS Invoice", sale.name, "consolidated_invoice")
            for sale in (doc, note, other)
        }
        invoices = [frappe.get_doc("Sales Invoice", name) for name in names]
        self.assertEqual(sum(invoice.total_taxes_and_charges for invoice in invoices), 36)
        self.assertEqual(sum(invoice.grand_total for invoice in invoices), 216)

    def test_the_consolidated_invoice_is_not_reported_again(self):
        from erpnext.accounts.doctype.pos_closing_entry.pos_closing_entry import (
            make_closing_entry_from_opening,
        )

        self.set_company(custom_fbr_sales_invoice_posting="Automatic")
        sales = [self.sale(), self.sale(qty=2)]
        closing = make_closing_entry_from_opening(self.opening)
        closing.insert().submit()
        name = frappe.db.get_value("POS Invoice", sales[0].name, "consolidated_invoice")
        invoice = frappe.get_doc("Sales Invoice", name)
        self.assertEqual((invoice.is_consolidated, invoice.grand_total), (1, 354))
        self.assertFalse(self.queue_item(invoice))
        self.assertRaisesRegex(
            frappe.ValidationError, "consolidates", fbr_queue.post_invoice_to_fbr, invoice.doctype, name
        )
        self.assertEqual(
            {row.name for row in get_open_invoices(self.company.name)}, {doc.name for doc in sales}
        )

    def test_service_fee(self):
        """Rs 1 on each invoice of an integrated till. FBR's interface has no field for it."""
        from erpnext.accounts.doctype.pos_closing_entry.pos_closing_entry import (
            make_closing_entry_from_opening,
        )

        fee = get_pos_fee_row(self.company.name)
        doc = self.sale(submit=False)
        doc.append("taxes", fee)
        doc.payments[0].amount = 119
        doc.save()
        doc.submit()
        self.assertEqual((doc.grand_total, doc.items[0].custom_tax_amount), (119, 18))
        payload = self.send(doc, fbr_answer()).call_args.kwargs["json"]
        self.assertEqual(payload["items"][0]["salesTaxApplicable"], 18)
        page = frappe.get_print(doc.doctype, doc.name, "FBR POS Invoice", no_letterhead=1)
        for text in ("POS Service Fee", "119.00"):
            self.assertIn(text, page)
        self.assertEqual(get_pos_fees(self.company.name, nowdate(), nowdate()), 1)
        # The invoice of the closing sums it up once more.
        make_closing_entry_from_opening(self.opening).insert().submit()
        self.assertEqual(get_pos_fees(self.company.name, nowdate(), nowdate()), 1)

    def test_outlet_of_the_till(self):
        self.set_company(custom_fbr_software_registration_no="HEAD-1")
        sale = self.sale()
        self.assertEqual(
            (sale.custom_province, get_fbr_print_data(sale).software_registration_no), ("PUNJAB", "HEAD-1")
        )
        outlet = {"doctype": "FBR Outlet", "company": self.company.name, "pos_profile": self.profile.name}
        frappe.get_doc(
            {
                **outlet,
                "outlet_name": f"_FBR {random_string(5)}",
                "province": "SINDH",
                "software_registration_no": "SHOP-1",
            }
        ).insert()
        sale = self.sale()
        self.assertEqual(
            (sale.custom_province, get_fbr_print_data(sale).software_registration_no), ("SINDH", "SHOP-1")
        )
        second = frappe.get_doc({**outlet, "outlet_name": f"_FBR {random_string(5)}"})
        self.assertRaisesRegex(frappe.ValidationError, "already has this POS Profile", second.insert)

    def test_report_for_one_till(self):
        other = self.invoice(submit=True)
        sale = self.sale()
        filters = {"company": self.company.name, "from_date": nowdate(), "to_date": nowdate()}

        def names(**more):
            rows = run("FBR Invoice Status", {**filters, **more})["result"]
            return {row["name"] for row in rows if isinstance(row, dict)}

        self.assertEqual(names(), {other.name, sale.name})
        self.assertEqual(names(pos_profile=self.profile.name), {sale.name})

    def test_missing_token_does_not_stop_a_till(self):
        self.set_company(custom_fbr_mode="Production", custom_fbr_sales_invoice_posting="Automatic")
        self.assertRaisesRegex(frappe.ValidationError, "Production", self.invoice, submit=True)
        self.assertTrue(self.queue_item(self.sale()))


class TestOpeningInvoices(FBRTestCase):
    def test_balances_from_before_erpnext(self):
        self.set_company(custom_fbr_sales_invoice_posting="Automatic")
        date = add_days(nowdate(), -5)
        tool = frappe.get_single("Opening Invoice Creation Tool")
        tool.update(
            {
                "company": self.company.name,
                "invoice_type": "Sales",
                "invoices": [
                    {
                        "party_type": "Customer",
                        "party": self.customer,
                        "outstanding_amount": 500,
                        "posting_date": date,
                        "due_date": date,
                        "temporary_opening_account": self.account("Temporary Opening"),
                    }
                ],
            }
        )
        doc = frappe.get_doc("Sales Invoice", tool.make_invoices()[0])
        # Without HS Code or taxes, on its own date, and none of FBR's business.
        self.assertEqual((doc.docstatus, doc.is_opening, str(doc.posting_date)), (1, "Yes", date))
        self.assertFalse(self.queue_item(doc))
        self.assertEqual(get_fbr_status(doc), "Not for FBR")
        self.assertRaisesRegex(
            frappe.ValidationError, "Opening invoices", fbr_queue.post_invoice_to_fbr, doc.doctype, doc.name
        )
        self.set_company(custom_fbr_reporting_since=date)
        self.assertEqual(get_open_invoices(self.company.name), [])
