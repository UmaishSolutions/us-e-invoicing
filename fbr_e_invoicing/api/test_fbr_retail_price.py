"""3rd Schedule goods are taxed on their retail price, whatever the customer pays."""

import frappe
from erpnext.controllers.sales_and_purchase_return import make_return_doc
from frappe.utils import flt, nowdate, random_string

from fbr_e_invoicing.api.build_fbr_payload import build_invoice_payload
from fbr_e_invoicing.api.fbr_retail_price import (
    ON_NET_TOTAL,
    ON_RETAIL_PRICE,
    TAXES,
    get_retail_price,
    get_sales_tax_accounts,
    is_offered,
    offer_charge_type,
    withdraw_charge_type,
)
from fbr_e_invoicing.api.fbr_test_case import FBRTestCase
from fbr_e_invoicing.api.fbr_validation import get_messages

try:
    from erpnext.selling.doctype.quotation.mapper import make_sales_order
    from erpnext.selling.doctype.sales_order.mapper import make_sales_invoice
    from erpnext.stock.doctype.delivery_note.mapper import make_sales_invoice as make_invoice_of_note
except ImportError:  # version 16
    from erpnext.selling.doctype.quotation.quotation import make_sales_order
    from erpnext.selling.doctype.sales_order.sales_order import make_sales_invoice
    from erpnext.stock.doctype.delivery_note.delivery_note import (
        make_sales_invoice as make_invoice_of_note,
    )

THIRD_SCHEDULE = "3rd Schedule Goods"
# Printed on the pack: retail price 100, sales tax 18, total 118.
RETAIL_PRICE = 100


class RetailPriceTestCase(FBRTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.soap = cls._item(
            f"_FBR Soap {random_string(5)}", THIRD_SCHEDULE, custom_fbr_retail_price=RETAIL_PRICE
        )

    def setUp(self):
        super().setUp()
        if not is_offered():
            self.skipTest("needs ERPNext 16.33")
        # What a test changes is undone in the database only.
        self.addCleanup(frappe.clear_document_cache, "Item", self.soap)
        self.addCleanup(frappe.clear_cache, doctype=TAXES)

    def row(self, item=None, qty=1, rate=80, **values):
        return {
            "item_code": item or self.soap,
            "qty": qty,
            "rate": rate,
            "price_list_rate": rate,
            "item_tax_template": self.template(),
            **values,
        }

    def sell(self, *rows, inside=False, **values):
        """An invoice whose prices include the sales tax or not."""
        doc = self.invoice(items=list(rows))
        for tax in doc.taxes:
            tax.included_in_print_rate = int(inside)
        doc.update(values)
        doc.save()
        self.assert_adds_up(doc)
        return doc

    def assert_adds_up(self, doc):
        self.assertAlmostEqual(
            doc.net_total + doc.total_taxes_and_charges, doc.grand_total, delta=0.02, msg=doc.as_dict()
        )
        self.assertAlmostEqual(sum(row.net_amount for row in doc.items), doc.net_total, places=2)

    def assert_accepted(self, doc, *values):
        """FBR's checks pass, and the items have these (value, retail value, sales tax)."""
        self.assertEqual(get_messages(doc)[0], [])
        items = build_invoice_payload(doc)["items"]
        self.assertEqual(
            [
                (
                    item["valueSalesExcludingST"],
                    item["fixedNotifiedValueOrRetailPrice"],
                    item["salesTaxApplicable"],
                )
                for item in items
            ],
            list(values),
        )
        self.assertEqual({item["rate"] for item in items}, {"18%"})


class TestSales(RetailPriceTestCase):
    def test_tax_on_top(self):
        doc = self.sell(self.row(qty=2), self.row(self.item, rate=118))
        self.assertEqual([tax.charge_type for tax in doc.taxes], [ON_RETAIL_PRICE])
        # 18% of the retail price of two, and of 118 as always.
        self.assertEqual((doc.net_total, doc.total_taxes_and_charges), (278, 57.24))
        self.assertEqual([row.custom_tax_amount for row in doc.items], [36, 21.24])
        self.assertEqual([row.custom_tax_rate for row in doc.items], [18, 18])
        self.assert_accepted(doc, (160, 200, 36), (118, 0, 21.24))

    def test_tax_inside_the_price(self):
        doc = self.sell(self.row(rate=118), self.row(self.item, rate=118), inside=True)
        self.assertEqual(doc.grand_total, 236)
        self.assert_accepted(doc, (100, 100, 18), (100, 0, 18))

        # The tax does not depend on what the customer pays.
        doc = self.sell(self.row(rate=108), inside=True)
        self.assertEqual(doc.grand_total, 108)
        self.assert_accepted(doc, (90, 100, 18))

    def test_other_goods_are_taxed_as_before(self):
        rows = [self.row(self.item, qty=qty, rate=rate) for qty, rate in ((1, 100), (1, 33.33), (3, 19.99))]
        for inside in (False, True):
            normal = self.sell(*rows, inside=inside)
            self.assertEqual([tax.charge_type for tax in normal.taxes], [ON_NET_TOTAL])
            mixed = self.sell(*rows, self.row(), inside=inside)
            self.assertEqual([tax.charge_type for tax in mixed.taxes], [ON_RETAIL_PRICE])
            for before, after in zip(normal.items, mixed.items, strict=False):
                self.assertAlmostEqual(before.net_amount, after.net_amount, delta=0.01)
                self.assertAlmostEqual(before.custom_tax_amount, after.custom_tax_amount, delta=0.01)

    def test_discounts(self):
        """The customer pays less. The tax on the retail price stays the same."""
        rows = self.row(rate=108), self.row(self.item, rate=118)
        for inside in (False, True):
            full = self.sell(*rows, inside=inside)
            for basis, values in (
                ("Grand Total", {"discount_amount": 10}),
                ("Grand Total", {"additional_discount_percentage": 10}),
                ("Net Total", {"discount_amount": 10}),
                ("Net Total", {"additional_discount_percentage": 10}),
            ):
                with self.subTest(inside=inside, basis=basis, **values):
                    doc = self.sell(*rows, inside=inside, apply_discount_on=basis, **values)
                    if basis == "Grand Total":
                        self.assertAlmostEqual(doc.grand_total, full.grand_total - doc.discount_amount)
                    else:
                        self.assertAlmostEqual(
                            doc.net_total, full.net_total - doc.discount_amount, delta=0.02
                        )
                    soap, other = build_invoice_payload(doc)["items"]
                    self.assertEqual(soap["salesTaxApplicable"], 18)
                    self.assertAlmostEqual(
                        other["salesTaxApplicable"], other["valueSalesExcludingST"] * 0.18, delta=0.01
                    )
                    self.assertEqual(get_messages(doc)[0], [])

    def test_discount_on_everything(self):
        doc = self.sell(self.row(), apply_discount_on="Grand Total", discount_amount=90)
        self.assertIn("The discount is higher than the price", get_messages(doc)[0][0])

    def test_taxes_on_top_of_the_sales_tax(self):
        """Distributors also collect income tax, on the total with the sales tax."""
        doc = self.invoice(items=[self.row(qty=100), self.row(self.item, qty=10, rate=118)])
        doc.append(
            "taxes",
            {
                "charge_type": "On Previous Row Total",
                "row_id": 1,
                "account_head": self.account("Further Tax 4%"),
                "description": "Tax on the total",
                "rate": 0.5,
            },
        )
        doc.save()
        full = doc.grand_total
        doc.update({"apply_discount_on": "Grand Total", "discount_amount": 500})
        doc.save()
        self.assertEqual(doc.grand_total, full - 500)
        self.assert_adds_up(doc)
        self.assertAlmostEqual(build_invoice_payload(doc)["items"][0]["salesTaxApplicable"], 1800)

    def test_units(self):
        doc = self.sell(self.row(rate=960, uom="Box", conversion_factor=12))
        self.assert_accepted(doc, (960, 1200, 216))
        self.assertEqual(build_invoice_payload(doc)["items"][0]["quantity"], 12)

    def test_foreign_currency(self):
        receivable = frappe.get_doc(
            doctype="Account",
            company=self.company.name,
            account_name="Debtors USD",
            parent_account=self.account("Accounts Receivable"),
            account_type="Receivable",
            account_currency="USD",
        ).insert()
        customer = self._party(
            "Customer", f"_FBR USD {random_string(5)}", tax_id="7654321", default_currency="USD"
        )
        self._address("Customer", customer)
        doc = self.invoice(
            customer=customer,
            currency="USD",
            conversion_rate=200,
            debit_to=receivable.name,
            items=[self.row(qty=1000, rate=0.4)],
        )
        # 18% of 100,000 rupees, which are 500 dollars.
        self.assertEqual((doc.net_total, doc.total_taxes_and_charges), (400, 90))
        self.assert_accepted(doc, (80000, 100000, 18000))

    def test_free_goods(self):
        """Buy two and get one free: the tax is due on all three."""
        doc = self.sell(self.row(qty=2), self.row(rate=0, is_free_item=1))
        self.assertEqual(doc.total_taxes_and_charges, 54)
        self.assert_accepted(doc, (160, 300, 54))
        self.assertEqual(build_invoice_payload(doc)["items"][0]["quantity"], 3)

    def test_sale_type_decides(self):
        """The same goods without the retail price, for example as an export."""
        doc = self.sell(self.row(custom_sale_type="Goods at zero-rate"))
        self.assertEqual((doc.taxes[0].charge_type, doc.items[0].custom_fbr_retail_price), (ON_NET_TOTAL, 0))
        self.assertEqual(doc.total_taxes_and_charges, 14.4)

        doc.items[0].custom_sale_type = THIRD_SCHEDULE
        doc.save()
        self.assertEqual(doc.items[0].custom_fbr_retail_price, RETAIL_PRICE)
        self.assertEqual(doc.total_taxes_and_charges, 18)

        # And back: the type of the tax can stay, it only makes a difference for 3rd Schedule goods.
        doc.items[0].custom_sale_type = "Goods at zero-rate"
        doc.save()
        self.assertEqual(doc.total_taxes_and_charges, 14.4)

    def test_price_of_the_day(self):
        doc = self.sell(self.row())
        frappe.db.set_value("Item", self.soap, "custom_fbr_retail_price", 120)
        doc.save()
        self.assertEqual(doc.items[0].custom_fbr_retail_price, RETAIL_PRICE)
        self.assert_accepted(doc, (80, 100, 18))
        self.assertIn("Row 1: the retail price is 100.00, but on the Item it is 120.00", get_messages(doc)[1])

        doc.items[0].custom_fbr_retail_price = 120
        doc.save()
        self.assert_accepted(doc, (80, 120, 21.6))
        self.assertEqual(get_messages(doc)[1], [])

    def test_tax_from_the_items_alone(self):
        """Without a taxes table, ERPNext takes the tax from the Item Tax Templates."""
        doc = self.invoice(items=[self.row(), self.row(self.item, rate=100)], taxes=())
        self.assertEqual([tax.charge_type for tax in doc.taxes], [ON_RETAIL_PRICE])
        self.assert_accepted(doc, (80, 100, 18), (100, 0, 18))

    def test_taxes_that_stay_as_they_are(self):
        doc = self.invoice(
            items=[self.row()],
            taxes=(("GST 18%", 18), ("Further Tax 4%", 4), ("Federal Excise Duty (FED)", 5)),
        )
        self.assertEqual(
            [tax.charge_type for tax in doc.taxes], [ON_RETAIL_PRICE, ON_NET_TOTAL, ON_NET_TOTAL]
        )
        item = build_invoice_payload(doc)["items"][0]
        self.assertEqual((item["salesTaxApplicable"], item["furtherTax"], item["fedPayable"]), (18, 3.2, 4))

    def test_company_without_fbr(self):
        self.set_company(custom_fbr_enabled=0)
        doc = self.invoice(items=[self.row()])
        self.assertEqual((doc.taxes[0].charge_type, doc.total_taxes_and_charges), (ON_NET_TOTAL, 14.4))
        self.assertEqual(get_sales_tax_accounts(self.company.name), [])


class TestOtherDocuments(RetailPriceTestCase):
    def document(self, doctype, **values):
        """A sales document over a bar of soap and something else, not saved yet."""
        date = {"Quotation": "transaction_date", "Sales Order": "transaction_date"}.get(
            doctype, "posting_date"
        )
        party = {"party_name": self.customer} if doctype == "Quotation" else {"customer": self.customer}
        return frappe.get_doc(
            {
                "doctype": doctype,
                "company": self.company.name,
                "currency": "PKR",
                date: nowdate(),
                "delivery_date": nowdate(),
                "items": [self.row(qty=2), self.row(self.item, rate=100)],
                "taxes": [
                    {
                        "charge_type": ON_NET_TOTAL,
                        "account_head": self.account("GST 18%"),
                        "description": "GST 18%",
                        "rate": 18,
                    }
                ],
                **party,
                **values,
            }
        )

    def test_same_total_from_quotation_to_invoice(self):
        quotation = self.document("Quotation").insert()
        quotation.submit()
        order = make_sales_order(quotation.name)
        order.delivery_date = nowdate()
        order.insert()
        order.submit()
        invoice = make_sales_invoice(order.name)
        invoice.custom_province = "PUNJAB"
        invoice.insert()
        for doc in (quotation, order, invoice):
            self.assertEqual(doc.taxes[0].charge_type, ON_RETAIL_PRICE, doc.doctype)
            self.assertEqual((doc.net_total, doc.total_taxes_and_charges), (260, 54), doc.doctype)
            self.assertEqual(doc.items[0].custom_fbr_retail_price, RETAIL_PRICE, doc.doctype)
        self.assert_accepted(invoice, (160, 200, 36), (100, 0, 18))

    def test_taxes_merged_from_delivery_notes(self):
        notes = [self.document("Delivery Note").insert() for _number in range(2)]
        invoice = None
        for note in notes:
            note.submit()
            invoice = make_invoice_of_note(note.name, invoice, args={"merge_taxes": 1})
        invoice.custom_province = "PUNJAB"
        invoice.insert()
        self.assertEqual([tax.charge_type for tax in invoice.taxes], ["Actual"])
        self.assertEqual(invoice.total_taxes_and_charges, 108)
        self.assert_accepted(invoice, *[(160, 200, 36), (100, 0, 18)] * 2)
        # Neither does opening and saving it change anything.
        invoice.reload()
        invoice.save()
        self.assert_accepted(invoice, *[(160, 200, 36), (100, 0, 18)] * 2)

    def test_return(self):
        doc = self.sell(self.row(qty=2), self.row(self.item, rate=100))
        doc.submit()
        # A new price does not change what was sold before.
        frappe.db.set_value("Item", self.soap, "custom_fbr_retail_price", 120)
        note = make_return_doc("Sales Invoice", doc.name)
        note.items[0].qty = -1
        note.insert()
        self.assertEqual(note.total_taxes_and_charges, -36)
        items = build_invoice_payload(note)["items"]
        self.assertEqual([item["salesTaxApplicable"] for item in items], [18, 18])
        self.assertEqual(items[0]["fixedNotifiedValueOrRetailPrice"], 100)

    def test_return_of_an_old_invoice(self):
        """What was taxed on its price is given back like that."""
        self.set_company(custom_fbr_enabled=0)
        doc = self.sell(self.row())
        doc.submit()
        self.set_company(custom_fbr_enabled=1)
        note = make_return_doc("Sales Invoice", doc.name)
        note.insert()
        self.assertEqual((note.taxes[0].charge_type, note.grand_total), (ON_NET_TOTAL, -doc.grand_total))


class TestBrowser(RetailPriceTestCase):
    def test_what_the_forms_ask_for(self):
        self.assertEqual(get_retail_price(self.soap), RETAIL_PRICE)
        self.assertEqual(get_retail_price(self.soap, "Goods at zero-rate"), 0)
        self.assertEqual(get_retail_price(self.item), 0)
        accounts = get_sales_tax_accounts(self.company.name)
        self.assertIn(self.account("GST 18%"), accounts)
        self.assertNotIn(self.account("Further Tax 4%"), accounts)

    def test_nothing_for_strangers(self):
        # Only in tests.
        frappe.set_user(self.user())  # nosemgrep
        self.assertEqual(get_retail_price(self.soap), 0)


class TestChargeType(RetailPriceTestCase):
    def options(self):
        return frappe.get_meta(TAXES).get_options("charge_type").split("\n")

    def test_added_to_the_types_of_erpnext(self):
        before = self.options()
        self.assertEqual(before[-1], ON_RETAIL_PRICE)
        self.assertIn(ON_NET_TOTAL, before)
        offer_charge_type()
        self.assertEqual(self.options(), before)

        sold = self.sell(self.row(qty=2))
        sold.submit()
        withdraw_charge_type()
        self.assertEqual(self.options(), before[:-1])
        # Without this app ERPNext can still work with what was sold.
        sold.reload()
        self.assertEqual((sold.taxes[0].charge_type, sold.total_taxes_and_charges), (ON_NET_TOTAL, 36))
        make_return_doc(sold.doctype, sold.name).insert()
        sold.cancel()
        # Without the type nothing is taxed in a new way.
        doc = self.invoice(items=[self.row(qty=10)])
        self.assertEqual((doc.taxes[0].charge_type, doc.total_taxes_and_charges), (ON_NET_TOTAL, 144))
        self.assertIn("update ERPNext", get_messages(doc)[0][0])

    def test_types_of_somebody_else_are_kept(self):
        name = frappe.db.exists("Property Setter", {"doc_type": TAXES, "field_name": "charge_type"})
        setter = frappe.get_doc("Property Setter", name)
        setter.update({"module": "", "value": f"{ON_NET_TOTAL}\nOn Weight"})
        setter.save()
        offer_charge_type()
        self.assertEqual(self.options(), [ON_NET_TOTAL, "On Weight", ON_RETAIL_PRICE])
        withdraw_charge_type()
        self.assertEqual(self.options(), [ON_NET_TOTAL, "On Weight"])
        self.assertEqual(flt(frappe.db.count("Property Setter", {"name": name})), 1)
