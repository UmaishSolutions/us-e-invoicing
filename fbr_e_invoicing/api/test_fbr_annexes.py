import frappe
from frappe.desk.query_report import run
from frappe.utils import add_days, add_months, get_first_day, nowdate

from fbr_e_invoicing.api.fbr_customs import make_export_declaration
from fbr_e_invoicing.api.test_fbr_customs import GOODS, CustomsTestCase
from fbr_e_invoicing.fbr_e_invoicing.report.fbr_return_annexes import fbr_return_annexes as report


class AnnexTestCase(CustomsTestCase):
    def run_report(self, annex, from_date=None, to_date=None):
        """[{name of the column: value}] and the message above it"""
        filters = {
            "company": self.company.name,
            "from_date": from_date or nowdate(),
            "to_date": to_date or nowdate(),
            "annex": annex,
        }
        columns, rows, message = report.execute(filters)[:3]
        names = [name for name, _fieldtype in report.COLUMNS[annex]]
        labels = [column["label"] for column in columns]
        self.assertEqual([label.partition(". ")[2] for label in labels[: len(names)]], names)
        names += labels[len(names) :]
        fields = [column["fieldname"] for column in columns]
        self.assertEqual(len(fields), len(set(fields)))
        lines = [dict(zip(names, [row[field] for field in fields], strict=True)) for row in rows]
        return lines, message

    def check(self, line, **expected):
        self.assertEqual({name: line[name] for name in expected}, expected)


class TestAnnexes(AnnexTestCase):
    def test_columns(self):
        # Counted on the forms: SRO 2271(I)/2026, 757(I)/2016, 918(I)/2019, 578(I)/2025, 55(I)/2025 and
        # 800(I)/2026.
        numbers = {annex: len(columns) for annex, columns in report.COLUMNS.items()}
        expected = {
            **{"A": 38, "B": 16, "C": 34, "C1": 13, "D": 12, "E": 9, "E1": 8, "F": 5, "G": 5},
            **{"H": 23, "H1": 16, "I": 25, "J": 14, "K": 7, "K Part B": 5, "K Ships": 6, "L": 21, "P": 5},
        }
        self.assertEqual(numbers, {f"Annex-{name}": number for name, number in expected.items()})
        for annex, columns in report.COLUMNS.items():
            names = [name for name, _fieldtype in columns]
            self.assertEqual(len(names), len(set(names)), annex)
            self.assertIn(annex, report.GET_ROWS)
            self.assertTrue(report.execute({"annex": annex})[0])

    def test_purchases_and_sales(self):
        sold = self.invoice(submit=True)
        bought = self.purchase(self.supplier)
        [line] = self.run_report("Annex-C")[0]
        self.check(line, **{"Invoice No.": sold.name, "Sales Tax/FED in ST Mode": 36})
        [line] = self.run_report("Annex-A")[0]
        self.check(line, **{"Document Number": bought.bill_no, "Sales Tax/FED in ST Mode": 180})

    def test_imports(self):
        if not frappe.db.exists("HS Code", "1511.9020"):
            frappe.get_doc(doctype="HS Code", code_number="1511.9020").insert()
        oil = {**GOODS, "hs_code": "1511.9020", "qty": 2000, "uom": "Kg", "fed": 2000, "sales_tax_rate": 0}
        self.declare(submit=False)
        doc = self.declare(
            items=[{**GOODS, "is_fixed_asset": 1}, {**oil, "sales_tax": 50}],
            collectorate="MCC Appraisement West",
            gd_type="HC",
        )
        first, second = self.run_report("Annex-B")[0]
        expected = {
            "Sr.": "1",
            "Collectorate": "MCC Appraisement West",
            "GD Type": "HC",
            "GD Number": doc.gd_no,
            "Type": "Capital Goods / Fixed Assets",
            "Sales Tax Rate": "18%",
            "Quantity, in case of Edible Oil (MT) and Ship for Breaking (LDT)": None,
            "Sales Taxable Value of Imports": 1200,
            "Sales Tax Paid at Import Stage": 216,
            "Value Addition Tax paid at Import Stage": 36,
            "FED Paid at Import Stage": 0,
            "Cash Number": "CR-1",
        }
        self.check(first, **expected)
        expected = {
            "Type": "Imports excluding fixed assets",
            # Nobody has entered a rate, and it is not nothing.
            "Sales Tax Rate": "",
            "Quantity, in case of Edible Oil (MT) and Ship for Breaking (LDT)": 2,
            "FED Paid at Import Stage": 0,
            "FED @ Rs. 1/Kg on Edible Oil": 2000,
        }
        self.check(second, **expected)

    def test_exports(self):
        doc = make_export_declaration(self.export().name)
        doc.update({"gd_no": "KAPE-EX-9", "gd_date": nowdate(), "consignment_no": "MR-1"})
        doc.items[0].short_shipped = 50
        doc.insert().submit()
        [line] = self.run_report("Annex-D")[0]
        expected = {
            "GD Number": "KAPE-EX-9",
            "HS Code": "0101.2100",
            "Value of Exports in Pak Rupees": 200,
            "Value of Short Shipment": 50,
            "Value of Goods Actually Shipped": 150,
            "Value of Goods Admissible for Refund": None,
            "MR/Consignment Shipping No.": "MR-1",
        }
        self.check(line, **expected)

    def test_payments(self):
        from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry

        invoice = self.invoice(submit=True)
        self.pay(self.export(), 100)
        bank = frappe.get_doc(doctype="Bank", bank_name="_FBR Bank of the Buyer").insert()
        account = frappe.get_doc(
            doctype="Bank Account",
            account_name="_FBR Buyer",
            bank=bank.name,
            party_type="Customer",
            party=self.customer,
        ).insert()
        payment = get_payment_entry("Sales Invoice", invoice.name, party_amount=100, bank_account=self.bank)
        payment.update(
            {"reference_no": "CHQ-77", "reference_date": nowdate(), "party_bank_account": account.name}
        )
        payment.insert().submit()
        self.pay(invoice, 36)
        # Not a payment, and none of this month
        self.invoice(is_return=1, return_against=invoice.name, items=self.returned(invoice), submit=True)
        lines, _message = self.run_report("Annex-C1")
        self.assertEqual([line["Payment: Amount Received"] for line in lines], [36, 100])
        expected = {
            "NTN": "7654321",
            "CNIC": "",
            "Type": "Registered",
            "Invoice: Number": invoice.name,
            "Invoice: HS Code": "0101.2100",
            "Invoice: Amount": 236,
            "Payment: Cheque No": "CHQ-77",
            "Payment: Issuing bank": bank.name,
        }
        self.check(lines[1], **expected)
        self.assertEqual(self.run_report("Annex-C1", add_days(nowdate(), 1), add_days(nowdate(), 2))[0], [])

    def pay(self, invoice, amount):
        """By a Journal Entry"""
        entry = frappe.get_doc(
            {
                "doctype": "Journal Entry",
                "company": self.company.name,
                "posting_date": nowdate(),
                "accounts": [
                    {"account": self.bank, "debit_in_account_currency": amount},
                    {
                        "account": invoice.debit_to,
                        "party_type": "Customer",
                        "party": invoice.customer,
                        "credit_in_account_currency": amount,
                        "reference_type": "Sales Invoice",
                        "reference_name": invoice.name,
                    },
                ],
            }
        ).insert()
        return entry.submit()

    def returned(self, invoice, qty=1):
        row = invoice.items[0]
        return [
            {
                "item_code": row.item_code,
                "qty": -qty,
                "rate": row.rate,
                "item_tax_template": row.item_tax_template,
                "sales_invoice_item": row.name,
            }
        ]

    def test_notes(self):
        invoice = self.invoice(submit=True)
        note = self.invoice(
            is_return=1,
            return_against=invoice.name,
            items=self.returned(invoice),
            custom_fbr_note_reason="Return of goods",
            submit=True,
        )
        # Written by hand, without a link to the row
        higher = self.invoice(
            is_debit_note=1,
            return_against=invoice.name,
            items=[{"item_code": self.item, "qty": 0, "rate": 50, "item_tax_template": self.template()}],
            custom_fbr_note_reason="Change in value of supply",
            submit=True,
        )
        bought = self.purchase(self.supplier, items=[{"item_code": self.item, "qty": 4, "rate": 1000}])
        sent_back = self.purchase(
            self.supplier,
            is_return=1,
            return_against=bought.name,
            items=[
                {
                    "item_code": self.item,
                    "qty": -1,
                    "rate": 1000,
                    "purchase_invoice_item": bought.items[0].name,
                }
            ],
        )
        lines, _message = self.run_report("Annex-I")
        numbers = [line["Debit/Credit Note: Number"] for line in lines]
        self.assertEqual(numbers[0], sent_back.name)
        self.assertEqual(set(numbers[1:]), {note.name, higher.name})
        expected = {
            "NTN": "1112223",
            "Type": "Registered",
            "Debit/Credit Note: Type": "Debit Note",
            "Original Invoice: Type": "Purchase Invoice",
            "Original Invoice: Number": bought.bill_no,
            "Original Invoice: Quantity": 4,
            "Original Invoice: Sales Tax/FED in ST Mode": 720,
            "Revised Invoice: Quantity": 3,
            "Revised Invoice: Value Excluding Sales Tax": 3000,
            "Difference Adjustable: Value Excluding Sales Tax": 1000,
            "Difference Adjustable: Sales Tax/FED in ST Mode": 180,
        }
        self.check(lines[0], **expected)
        by_number = {line["Debit/Credit Note: Number"]: line for line in lines}
        expected = {
            "Debit/Credit Note: Type": "Credit Note",
            "Debit/Credit Note: Reason": "Return of goods",
            "Original Invoice: Type": "Sale Invoice",
            "Original Invoice: Number": invoice.name,
            "Original Invoice: Value Excluding Sales Tax": 200,
            "Revised Invoice: Value Excluding Sales Tax": 100,
            "Difference Adjustable: Quantity": 1,
            "Difference Adjustable: Sales Tax/FED in ST Mode": 18,
        }
        self.check(by_number[note.name], **expected)
        expected = {
            "Debit/Credit Note: Type": "Debit Note",
            "Original Invoice: Sales Tax/FED in ST Mode": 36,
            "Revised Invoice: Sales Tax/FED in ST Mode": 45,
            "Difference Adjustable: Sales Tax/FED in ST Mode": -9,
        }
        self.check(by_number[higher.name], **expected)

    def test_who_may_see_it(self):
        filters = {
            "company": self.company.name,
            "from_date": nowdate(),
            "to_date": nowdate(),
            "annex": "Annex-H1",
        }
        with self.set_user(self.user("Accounts User")):
            self.assertIn("columns", run("FBR Return Annexes", filters))
        # Those who may not see the return
        with self.set_user(self.user("Stock User")):
            self.assertRaises(frappe.PermissionError, run, "FBR Return Annexes", filters)


class StockTestCase(AnnexTestCase):
    def setUp(self):
        super().setUp()
        self.stores = frappe.db.get_value(
            "Warehouse", {"company": self.company.name, "warehouse_name": "Stores"}
        )
        self.month = get_first_day(nowdate())

    def goods(self, name, sale_type="Goods at standard rate (default) - Registered Buyer", **values):
        return self._item(f"_FBR Goods {name}", sale_type, is_stock_item=1, item_name=name, **values)

    def move(self, purpose, items, posting_date=None):
        """A Stock Entry. `items`: [(item, quantity, rate, finished)]"""
        doc = frappe.new_doc("Stock Entry")
        doc.update(
            {
                "stock_entry_type": purpose,
                "purpose": purpose,
                "company": self.company.name,
                "set_posting_time": 1,
                "posting_date": posting_date or nowdate(),
            }
        )
        for item_code, qty, rate, *finished in items:
            comes_in = purpose == "Material Receipt" or bool(finished)
            doc.append(
                "items",
                {
                    "item_code": item_code,
                    "qty": qty,
                    "basic_rate": rate,
                    "is_finished_item": int(bool(finished)),
                    "t_warehouse" if comes_in else "s_warehouse": self.stores,
                },
            )
        return doc.insert().submit()

    def sell(self, item, qty, **values):
        row = {"item_code": item, "qty": qty, "rate": 500, "warehouse": self.stores}
        return self.invoice(
            items=[row], taxes=(), update_stock=1, custom_submit_to_fbr=0, submit=True, **values
        )

    def buy(self, item, qty, rate, taxes=(), **values):
        row = {"item_code": item, "qty": qty, "rate": rate, "warehouse": self.stores}
        return self.purchase(self.supplier, items=[row], taxes=taxes, update_stock=1, **values)


class TestStockAnnexes(StockTestCase):
    OTHER = ("Other Stock Movements: Quantity", "Other Stock Movements: Value")

    def test_goods_bought_and_sold(self):
        taxed, exempt = self.goods("Taxed"), self.goods("Exempt", "Exempt goods")
        self.move("Material Receipt", [(taxed, 10, 100)], posting_date=add_days(self.month, -1))
        self.buy(taxed, 10, 100)
        self.buy(exempt, 5, 20)
        self.sell(taxed, 4)
        self.sell(exempt, 1)
        abroad = self.export()
        self.sell(taxed, 3, customer=abroad.customer, customer_address=abroad.customer_address)
        lines, message = self.run_report("Annex-H1", self.month)
        self.assertNotIn("last two columns", message)
        self.assertEqual([line["Sales Tax Rate"] for line in lines], ["18%", "Exempt"])
        expected = {
            "Sr. No": "1",
            "HS Code": "0101.2100",
            "Unit of Measure": "Numbers, pieces, units",
            "Opening Balance: Value of Goods": 1000,
            "Opening Balance: Quantity of Goods": 10,
            "Goods Purchased/Imported: Value of Goods": 1000,
            # What the goods have cost, not what they were sold for
            "Domestic Taxable Supplies: Value of Goods": 400,
            "Domestic Taxable Supplies: Quantity of Goods": 4,
            "Exempt goods: Quantity of Goods": 0,
            "Domestic Zero-Rated supplies/Exports: Value of Goods": 300,
            "Domestic Zero-Rated supplies/Exports: Quantity of Goods": 3,
            "Closing Balance: Value of Goods": 1300,
            "Closing Balance: Quantity of Goods": 13,
            **dict.fromkeys(self.OTHER, 0),
        }
        self.check(lines[0], **expected)
        expected = {"Exempt goods: Value of Goods": 20, "Closing Balance: Quantity of Goods": 4}
        self.check(lines[1], **expected)

    def test_other_movements(self):
        item = self.goods("Lost")
        self.buy(item, 10, 100)
        self.move("Material Issue", [(item, 2, 0)])
        [line], message = self.run_report("Annex-H1", self.month)
        self.check(line, **{"Closing Balance: Quantity of Goods": 10})
        self.check(line, **dict(zip(self.OTHER, (-2, -200), strict=True)))
        self.assertIn("last two columns", message)
        # Without anything in stock or moved there is no line.
        months_ago = add_months(self.month, -2)
        self.assertEqual(self.run_report("Annex-H1", months_ago, months_ago)[0], [])

    def test_goods_made(self):
        material, product = self.goods("Material"), self.goods("Product")
        self.buy(material, 10, 100)
        self.move("Repack", [(material, 6, 0), (product, 3, 200, True)])
        self.sell(product, 1)
        abroad = self.export()
        self.sell(product, 1, customer=abroad.customer, customer_address=abroad.customer_address)
        self.move("Material Issue", [(product, 1, 0)])
        [line], message = self.run_report("Annex-J", self.month)
        expected = {
            "HS Code": "0101.2100",
            "Description": "Product",
            "Quantity in Opening Stock": 0,
            "Quantity Produced During the Month": 3,
            "Value of Quantity Produced during the Month": 600,
            "Quantity Supplied Locally": 1,
            "Value of Supplies (Local)": 200,
            "Quantity Exported": 1,
            "Value of Supplies (Export)": 200,
            "Quantity of Closing Stock": 1,
            "Value of Closing Stock": 200,
        }
        self.check(line, **expected)
        self.check(line, **dict(zip(self.OTHER, (-1, -200), strict=True)))
        self.assertIn("Manufacturers", message)
        # The material is not made here. It was used up, which FBR's form has no column for.
        [line] = self.run_report("Annex-H1", self.month)[0]
        self.check(line, **{"Goods Purchased/Imported: Quantity of Goods": 10})
        self.check(line, **dict(zip(self.OTHER, (-6, -600), strict=True)))
