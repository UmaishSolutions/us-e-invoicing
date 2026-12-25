import frappe
from erpnext.controllers.sales_and_purchase_return import make_return_doc
from frappe.desk.notifications import get_open_count
from frappe.utils import add_days, flt, nowdate

from fbr_e_invoicing.api import fbr_customs
from fbr_e_invoicing.api.fbr_customs import DECLARATION, EXPORT, IMPORT
from fbr_e_invoicing.api.fbr_dashboard import RETURN, get_month_checks
from fbr_e_invoicing.api.fbr_purchase import get_purchases
from fbr_e_invoicing.api.fbr_test_case import STANDARD
from fbr_e_invoicing.api.test_fbr_return import ReturnTestCase

# One line of a declaration as a commercial importer gets it.
GOODS = {
    "description": "Bearings",
    "hs_code": "0101.2100",
    "qty": 10,
    "value": 1000,
    "customs_duties": 200,
    "sales_tax_rate": 18,
    "additional_sales_tax": 36,
    "income_tax": 80,
}


class CustomsTestCase(ReturnTestCase):
    def setUp(self):
        super().setUp()
        self.abroad = self._party("Supplier", "_FBR Exporter in China", country="China")
        self.bank = self.account("Cash")

    def declare(self, items=None, submit=True, **values):
        doc = frappe.get_doc(
            {
                "doctype": DECLARATION,
                "direction": IMPORT,
                "company": self.company.name,
                "gd_no": f"KAPW-HC-{frappe.generate_hash(length=6)}",
                "gd_date": nowdate(),
                "cash_no": "CR-1",
                "cash_date": nowdate(),
                "paid_from": self.bank,
                "items": items or [GOODS],
                **values,
            }
        ).insert()
        return doc.submit() if submit else doc

    def book(self, declaration):
        entry = fbr_customs.make_journal_entry(declaration.name)
        entry.insert()
        return entry.submit()


class TestImports(CustomsTestCase):
    def test_amounts(self):
        doc = self.declare(submit=False, other_charges=5)
        [row] = doc.items
        self.assertEqual((row.taxable_value, row.sales_tax), (1200, 216))
        self.assertEqual((doc.total_duties, doc.total_sales_tax, doc.total_income_tax), (200, 216, 80))
        self.assertEqual(doc.total_paid, 200 + 216 + 36 + 80 + 5)
        # The papers count, not the rate.
        row.sales_tax = 217
        doc.save()
        self.assertEqual((doc.items[0].sales_tax, doc.total_sales_tax), (217, 217))
        self.assertEqual(str(doc.posting_date), nowdate())

    def test_imports_in_the_return(self):
        invoice = self.purchase(self.abroad, rate=900, taxes=())
        self.purchase(self.abroad, rate=50, taxes=())
        self.declare(invoices=[{"invoice_type": "Purchase Invoice", "invoice": invoice.name}])
        self.declare(items=[{**GOODS, "is_fixed_asset": 1, "additional_sales_tax": 0}])
        self.declare(submit=False)
        doc = self.make()
        # The declaration has taken the place of its invoice. The other invoice has none yet.
        self.assertEqual(self.rows(doc, "gross_value"), {"3": 1250, "4": 1200})
        tax = self.rows(doc)
        self.assertEqual((tax["3"], tax["4"], tax["5"]), (252, 216, 468))
        self.assertIn("their Journal Entry is missing", doc.to_check)

    def test_invoice_with_sales_tax_of_its_own(self):
        invoice = self.purchase(self.abroad)
        frappe.clear_messages()
        self.declare(invoices=[{"invoice_type": "Purchase Invoice", "invoice": invoice.name}])
        self.assertIn("sales tax of its own", str(frappe.get_message_log()))
        doc = self.make()
        self.assertEqual(self.rows(doc)["3"], 252)
        self.assertIn(invoice.name, doc.to_check)

    def test_booking(self):
        doc = self.declare(other_charges=5)
        entry = self.book(doc)
        amounts = {
            frappe.db.get_value("Account", row.account, "account_name"): flt(row.debit - row.credit)
            for row in entry.accounts
        }
        self.assertEqual(
            amounts,
            {
                "Sales Tax on Imports": 216,
                "Value Addition Tax on Imports": 36,
                "Income Tax Paid on Imports": 80,
                "Customs Duties": 205,
                "Cash": -537,
            },
        )
        self.assertRaisesRegex(
            frappe.ValidationError, "booked already", fbr_customs.make_journal_entry, doc.name
        )
        self.assertRaisesRegex(frappe.ValidationError, "Cancel its Journal Entry", doc.cancel)
        result = self.make()
        self.assertNotIn("Journal Entry is missing", result.to_check)
        self.assertNotIn("Other documents than invoices", result.to_check)

        # What is set off leaves the accounts that the customs entry has filled.
        self.invoice(items=[{"item_code": self.item, "qty": 1, "rate": 2000}], submit=True)
        payable = self.account_of("Sales Tax Payable to FBR", "GST 18%")
        result = self.make_again(result, payable_account=payable)
        booking = dict(result.booking)
        self.assertEqual(booking[doc.sales_tax_account], -216)
        self.assertEqual(booking[doc.additional_sales_tax_account], -36)
        self.assertEqual(booking[payable], -(360 - 252))
        self.assertNotIn(None, booking)

    def make_again(self, doc, **values):
        from fbr_e_invoicing.api.fbr_return import get_booking

        doc.update(values)
        doc.no_input_tax_limit = 1
        doc.save()
        doc.submit()
        return frappe._dict(booking=get_booking(doc))

    def test_accounts_are_chosen_once(self):
        first = self.declare()
        other = self.account_of("Input Tax at the Customs", "GST 18%")
        first.sales_tax_account = other
        first.save()
        second = self.declare(paid_from=None, submit=False)
        self.assertEqual((second.sales_tax_account, second.paid_from), (other, self.bank))
        self.assertEqual(second.duty_account, first.duty_account)
        elsewhere = frappe.db.get_value("Account", {"company": ["!=", self.company.name], "is_group": 0})
        second.duty_account = elsewhere
        self.assertRaisesRegex(frappe.ValidationError, "account of the Company", second.save)
        dollars = self.account_of("Clearing Agent Abroad", "GST 18%")
        frappe.db.set_value("Account", dollars, "account_currency", "USD")
        second.reload()
        second.paid_from = dollars
        self.assertRaisesRegex(frappe.ValidationError, "Paid From has to be an account in PKR", second.save)

    def test_accounts_only_for_importers(self):
        names = ["Sales Tax on Imports", "Customs Duties"]
        filters = {"company": self.company.name, "account_name": ["in", names]}
        self.assertFalse(frappe.db.exists("Account", filters))
        self.declare(submit=False)
        self.assertEqual(frappe.db.count("Account", filters), 2)

    def test_return_notices_a_new_declaration(self):
        doc = self.make()
        self.assertFalse(doc.is_outdated())
        self.declare(submit=False)
        self.assertFalse(doc.is_outdated())
        self.declare()
        self.assertTrue(doc.is_outdated())

    def test_mistakes(self):
        doc = self.declare()
        with self.assertRaises(frappe.DuplicateEntryError):
            self.declare(gd_no=doc.gd_no.lower())
        # The customs begin again with the first number.
        frappe.clear_messages()
        self.declare(gd_no=doc.gd_no, gd_date=add_days(nowdate(), -400), submit=False)
        self.assertIn("Check the GD Date", str(frappe.get_message_log()))
        with self.assertRaisesRegex(frappe.ValidationError, "future"):
            self.declare(gd_date=add_days(nowdate(), 1))
        elsewhere = self.purchase(self.abroad, taxes=())
        elsewhere.db_set("company", "Another Company")
        with self.assertRaisesRegex(frappe.ValidationError, "choose an invoice"):
            self.declare(invoices=[{"invoice_type": "Purchase Invoice", "invoice": elsewhere.name}])
        # A number that was cancelled is free again.
        doc.cancel()
        self.declare(gd_no=doc.gd_no)

    def test_what_has_no_declaration(self):
        service = self._item("_FBR Hosting Abroad", "Services", custom_hs_code="")
        goods = self.purchase(self.abroad, taxes=())
        self.purchase(self.abroad, taxes=(), items=[{"item_code": service, "qty": 1, "rate": 10}])
        self.purchase(self.supplier)
        export = self.export()

        def get_routes():
            period = nowdate(), nowdate()
            purchases = get_purchases(self.company.name, *period)
            checks = get_month_checks(self.company.name, *period, purchases)
            return {
                check["route"][1]: check["route"][2]["name"][1]
                for check in checks
                if "without a Goods Declaration" in check["text"]
            }

        self.assertEqual(get_routes(), {"Purchase Invoice": [goods.name], "Sales Invoice": [export.name]})
        self.declare(invoices=[{"invoice_type": "Purchase Invoice", "invoice": goods.name}])
        declaration = fbr_customs.make_export_declaration(export.name)
        declaration.update({"gd_no": "KAPE-EX-1", "gd_date": nowdate()})
        declaration.insert().submit()
        self.assertEqual(get_routes(), {})

    def test_from_the_invoice(self):
        invoice = self.purchase(self.abroad, rate=900, taxes=())
        doc = fbr_customs.make_goods_declaration(invoice.name)
        self.assertEqual(
            (doc.direction, doc.company, doc.invoices[0].invoice), (IMPORT, self.company.name, invoice.name)
        )
        [row] = doc.items
        self.assertEqual(
            (row.item_code, row.hs_code, row.value, row.sales_tax_rate), (self.item, "0101.2100", 900, 18)
        )
        doc.update({"gd_no": "KAPW-HC-7", "gd_date": nowdate(), "paid_from": self.bank})
        doc.insert()
        self.assertEqual(doc.invoices[0].party_name, self.abroad)
        found = get_open_count("Purchase Invoice", invoice.name, ["FBR Goods Declaration"])
        links = {row["doctype"]: row["count"] for row in found["count"]["external_links_found"]}
        self.assertEqual(links, {DECLARATION: 1})

    def test_duties_become_part_of_the_goods(self):
        one, two = (
            self._item(f"_FBR Import {name}", STANDARD, is_stock_item=1, item_name=f"Import {name}")
            for name in ("A", "B")
        )
        invoice = self.purchase(
            self.abroad,
            taxes=(),
            update_stock=1,
            items=[
                {"item_code": one, "qty": 10, "rate": 100, "warehouse": self.stores()},
                {"item_code": two, "qty": 5, "rate": 100, "warehouse": self.stores()},
            ],
        )
        items = [
            {**GOODS, "item_code": one, "customs_duties": 200},
            {**GOODS, "item_code": two, "customs_duties": 50, "fed": 25},
        ]
        doc = self.declare(items=items, other_charges=15)
        self.assertRaisesRegex(
            frappe.ValidationError,
            "bring the goods into stock",
            fbr_customs.make_landed_cost_voucher,
            doc.name,
        )
        doc = self.declare(
            items=items,
            other_charges=15,
            invoices=[{"invoice_type": "Purchase Invoice", "invoice": invoice.name}],
        )
        voucher = fbr_customs.make_landed_cost_voucher(doc.name)
        # Its own duties, and 15 by value: 10 and 5.
        self.assertEqual(
            {row.item_code: row.applicable_charges for row in voucher.items}, {one: 210, two: 80}
        )
        voucher.insert()
        voucher.submit()
        rates = dict(
            frappe.get_all(
                "Stock Ledger Entry",
                filters={"voucher_no": invoice.name, "is_cancelled": 0},
                fields=["item_code", "valuation_rate"],
                as_list=True,
            )
        )
        self.assertEqual(rates, {one: 121, two: 116})

    def test_duties_of_goods_with_other_names(self):
        invoice = self.purchase(
            self.abroad,
            taxes=(),
            update_stock=1,
            items=[
                {
                    "item_code": self._item("_FBR Import C", STANDARD, is_stock_item=1),
                    "qty": 10,
                    "rate": 100,
                    "warehouse": self.stores(),
                }
            ],
        )
        doc = self.declare(invoices=[{"invoice_type": "Purchase Invoice", "invoice": invoice.name}])
        voucher = fbr_customs.make_landed_cost_voucher(doc.name)
        self.assertEqual(voucher.distribute_charges_based_on, "Amount")
        voucher.insert()
        self.assertEqual(voucher.items[0].applicable_charges, 200)

    def stores(self):
        return frappe.db.get_value("Warehouse", {"company": self.company.name, "warehouse_name": "Stores"})

    def test_who_may_do_what(self):
        with self.set_user(self.user("Purchase User", "Accounts User")):
            doc = self.declare()
            self.assertRaises(frappe.PermissionError, doc.cancel)
        with self.set_user(self.user("Purchase User")):
            doc = self.declare(submit=False)
            self.assertRaises(frappe.PermissionError, doc.submit)
        with self.set_user(self.user("Sales User")):
            self.assertRaises(frappe.PermissionError, self.declare, submit=False)


class TestExports(CustomsTestCase):
    def test_export(self):
        invoice = self.export()
        doc = fbr_customs.make_export_declaration(invoice.name)
        doc.update(
            {
                "gd_no": "KAPE-EX-55",
                "gd_date": nowdate(),
                "consignment_no": "MR-9",
                "consignment_date": nowdate(),
                "cash_no": "typed by mistake",
            }
        )
        doc.items[0].update({"short_shipped": 20, "customs_duties": 5})
        doc.insert()
        self.assertEqual((doc.total_value, doc.total_short_shipped, doc.total_paid), (200, 20, 0))
        self.assertEqual((doc.cash_no, doc.sales_tax_account, doc.items[0].customs_duties), (None, None, 0))
        doc.items[0].short_shipped = 300
        self.assertRaisesRegex(frappe.ValidationError, "more than was declared", doc.save)
        doc.reload()
        doc.submit()
        # Exports are in the return by their invoices.
        self.assertEqual(self.rows(self.make(), "gross_value"), {"11": 200})
        self.assertRaisesRegex(
            frappe.ValidationError, "of an import", fbr_customs.make_journal_entry, doc.name
        )
        [row] = fbr_customs.get_declared_items(self.company.name, nowdate(), nowdate(), EXPORT)
        self.assertEqual((row.gd_no, row.value, row.consignment_no), ("KAPE-EX-55", 200, "MR-9"))

    def declare_export(self, invoice, gd_no):
        declaration = fbr_customs.make_export_declaration(invoice.name)
        declaration.update({"gd_no": gd_no, "gd_date": nowdate()})
        declaration.insert().submit()
        return declaration

    def test_declaration_proves_the_export(self):
        """Without an address and in rupees, nothing else shows that the goods went abroad."""
        invoice = self.invoice(
            items=[{"item_code": self.item, "qty": 2, "rate": 100}],
            taxes=(),
            custom_submit_to_fbr=0,
            customer=self._party("Customer", "_FBR Buyer without Address"),
            submit=True,
        )
        doc = self.make()
        self.assertNotIn("11", self.rows(doc, "gross_value"))
        declaration = self.declare_export(invoice, "KAPE-EX-57")
        self.assertTrue(frappe.get_doc(RETURN, doc.name).is_outdated())
        doc.save()
        self.assertEqual(self.rows(doc, "gross_value"), {"11": 200})
        self.assertFalse(frappe.get_doc(RETURN, doc.name).is_outdated())

        note = make_return_doc("Sales Invoice", invoice.name)
        note.update({"custom_submit_to_fbr": 0, "set_posting_time": 1})
        note.insert().submit()
        documents = [frappe._dict(row.as_dict()) for row in (invoice, note)]
        self.assertEqual(fbr_customs.get_abroad("Sales Invoice", documents), {invoice.name, note.name})
        declaration.cancel()
        self.assertEqual(fbr_customs.get_abroad("Sales Invoice", documents), set())

    def test_declaration_counts_for_the_delivery(self):
        customer = self._party("Customer", "_FBR Buyer without Address")
        documents = [
            frappe._dict(name=name, company=self.company.name, currency="PKR")
            for name in ("_FBR-DN-1", "_FBR-DN-2")
        ]
        invoice = self.invoice(
            items=[{"item_code": self.item, "qty": 1, "rate": 100}],
            taxes=(),
            custom_submit_to_fbr=0,
            customer=customer,
            submit=True,
        )
        invoice.items[0].db_set("delivery_note", "_FBR-DN-1")
        self.assertEqual(fbr_customs.get_abroad("Delivery Note", documents), set())
        self.declare_export(invoice, "KAPE-EX-58")
        self.assertEqual(fbr_customs.get_abroad("Delivery Note", documents), {"_FBR-DN-1"})
        self.assertEqual(fbr_customs.get_abroad("POS Invoice", documents), set())
