import frappe
from frappe.utils import add_days, format_date, nowdate

from fbr_e_invoicing.api.fbr_documents import (
    MAX_LENGTH_BESIDE,
    MAX_LINES_BESIDE,
    _get_batches,
    arrange_terms,
    as_lines,
    get_document_data,
    get_payment_data,
    get_tax_numbers,
)
from fbr_e_invoicing.api.fbr_print import get_fbr_print_data
from fbr_e_invoicing.api.fbr_print_formats import PRINT_FORMATS
from fbr_e_invoicing.api.fbr_test_case import STANDARD, FBRTestCase


class DocumentTestCase(FBRTestCase):
    def document(self, doctype, submit=False, items=None, taxes=(("GST 18%", 18),), included=0, **values):
        """A Quotation, Sales Order, Delivery Note or Purchase Order for one item."""
        party = {
            "Quotation": {"quotation_to": "Customer", "party_name": self.customer},
            "Purchase Order": {"supplier": getattr(self, "supplier", None)},
        }.get(doctype, {"customer": self.customer})
        tax = {
            "charge_type": "On Net Total",
            "included_in_print_rate": included,
            **({"category": "Total", "add_deduct_tax": "Add"} if doctype == "Purchase Order" else {}),
        }
        doc = frappe.get_doc(
            {
                "doctype": doctype,
                "company": self.company.name,
                "currency": "PKR",
                "transaction_date": nowdate(),
                "posting_date": nowdate(),
                "delivery_date": add_days(nowdate(), 7),
                "schedule_date": add_days(nowdate(), 7),
                "items": items or [{"item_code": self.item, "qty": 2, "rate": 100}],
                "taxes": [
                    {**tax, "account_head": self.account(name), "description": name, "rate": rate}
                    for name, rate in taxes
                ],
                **party,
                **values,
            }
        ).insert()
        return doc.submit() if submit else doc

    def get_totals(self, data):
        return [(row.label, row.amount) for row in data.totals]

    def render(self, doc, print_format=None):
        return frappe.get_print(
            doc.doctype, doc.name, print_format or PRINT_FORMATS[doc.doctype], no_letterhead=1
        )


class TestDocuments(DocumentTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.supplier = cls._party("Supplier", f"_FBR Supplier {cls.company.abbr}", tax_id="3456789")

    def test_every_document(self):
        for doctype, title, party in (
            ("Quotation", "QUOTATION", self.customer),
            ("Sales Order", "SALES ORDER", self.customer),
            ("Purchase Order", "PURCHASE ORDER", self.supplier),
            ("Delivery Note", "DELIVERY CHALLAN", self.customer),
        ):
            doc = self.document(doctype)
            data = get_document_data(doc)
            self.assertEqual((data.title, data.notice, data.party.name), (title, "DRAFT", party))
            page = self.render(doc)
            for text in (title, doc.name, party, "DRAFT", "0101.2100", 'alt="Details"', self.company.name):
                self.assertIn(text, page)
            # FBR has nothing to do with these.
            self.assertNotIn("DigitalInvoicingSystemLogo", page)
            self.assertNotIn("FBR QR Code", page)

    def test_challan_says_nothing_about_prices(self):
        doc = self.document("Delivery Note", items=[{"item_code": self.item, "qty": 3, "rate": 4321.25}])
        data = get_document_data(doc)
        self.assertEqual((data.priced, data.totals, data.total_qty, data.in_words), (False, [], 3, ""))
        self.assertNotIn("Grand Total", data.letterhead.details)
        page = self.render(doc)
        for text in ("4,321.25", "4321.25", "12,963.75"):
            self.assertNotIn(text, page)

    def test_challan_facts(self):
        doc = self.document(
            "Delivery Note",
            po_no="PO-7",
            transporter_name="Karvan",
            vehicle_no="LES-1234",
            lr_no="KG-1",
            lr_date=nowdate(),
        )
        facts = dict(get_document_data(doc).facts)
        self.assertEqual(facts["Customer's Order"], "PO-7")
        self.assertEqual((facts["Transporter"], facts["Vehicle No"]), ("Karvan", "LES-1234"))
        self.assertEqual(facts["Bilty No"], f"KG-1, {format_date(nowdate())}")
        self.assertNotIn("Driver", facts)

    def test_serial_and_batch_numbers(self):
        self.assertEqual(
            _get_batches(frappe._dict(batch_no="B-1", serial_no="S-1\nS-2\n S-1\n")),
            "Batch: B-1; Serial No: S-1, S-2",
        )
        self.assertEqual(_get_batches(frappe._dict()), "")
        bundle = frappe.generate_hash(length=10)
        for idx, serial in enumerate(("S-3", "S-4"), 1):
            frappe.get_doc(
                doctype="Serial and Batch Entry",
                parent=bundle,
                parenttype="Serial and Batch Bundle",
                parentfield="entries",
                idx=idx,
                serial_no=serial,
                batch_no="B-2",
            ).db_insert()
        self.assertEqual(
            _get_batches(frappe._dict(serial_and_batch_bundle=bundle)), "Batch: B-2; Serial No: S-3, S-4"
        )

    def test_totals_add_up(self):
        """From the first row to the grand total, whatever the prices include."""
        for values, expected in (
            ({}, [("Total", 200), ("GST 18%", 36), ("Grand Total (PKR)", 236)]),
            ({"taxes": ()}, [("Value", 200), ("Grand Total (PKR)", 200)]),
            (
                {"apply_discount_on": "Net Total", "discount_amount": 50},
                [
                    ("Total", 200),
                    ("Discount", -50),
                    ("Value After Discount", 150),
                    ("GST 18%", 27),
                    ("Grand Total (PKR)", 177),
                ],
            ),
            (
                {"included": 1, "items": [{"item_code": self.item, "qty": 2, "rate": 118}]},
                [("Total", 200), ("GST 18%", 36), ("Grand Total (PKR)", 236)],
            ),
            (
                {"apply_discount_on": "Grand Total", "discount_amount": 118},
                [
                    ("Total", 100),
                    ("GST 18%", 18),
                    ("Grand Total (PKR)", 118),
                    ("Discount (already deducted)", 118),
                ],
            ),
        ):
            data = get_document_data(self.document("Quotation", **values))
            self.assertEqual(self.get_totals(data), expected)
            # The amounts of the items are those that the first row adds up.
            self.assertAlmostEqual(sum(item.amount for item in data["items"]), expected[0][1], 2)

    def test_rounded_total(self):
        doc = self.document("Quotation", items=[{"item_code": self.item, "qty": 1, "rate": 99.6}], taxes=())
        self.assertEqual(self.get_totals(get_document_data(doc))[-1], ("Rounded Total", 100))

    def test_party(self):
        customer = frappe.get_doc("Customer", self.customer)
        customer.db_set("stn", "0300765432101")
        shipping = frappe.get_doc(
            doctype="Address",
            address_title="Warehouse",
            address_type="Shipping",
            address_line1="Warehouse 7 <b>& Co</b>",
            city="Karachi",
            country="Pakistan",
            links=[{"link_doctype": "Customer", "link_name": self.customer}],
        ).insert()
        rows = dict(
            get_document_data(self.document("Sales Order", shipping_address_name=shipping.name)).party.rows
        )
        self.assertEqual((rows["NTN"], rows["STRN"]), ("7654321", "0300765432101"))
        self.assertIn("1 Main Road", rows["Address"])
        self.assertEqual(rows["Deliver To"][0], "Warehouse 7 & Co")
        # The driver only needs to know where to go.
        doc = self.document("Delivery Note", shipping_address_name=shipping.name)
        rows = dict(get_document_data(doc).party.rows)
        self.assertNotIn("Address", rows)
        self.assertIn("Deliver To", rows)

    def test_label_of_the_tax_number(self):
        customer = frappe.get_doc("Customer", self.customer)
        customer.db_set({"tax_id": "", "ntn": "", "nic": "35202-1234567-1"})
        numbers = get_tax_numbers("Customer", self.customer)
        self.assertEqual((numbers.label, numbers.ntn, numbers.strn), ("CNIC", "35202-1234567-1", ""))
        supplier = self._party("Supplier", "_FBR Supplier", tax_id="2345678-9", custom_stn="0300234567801")
        numbers = get_tax_numbers("Supplier", supplier)
        self.assertEqual((numbers.label, numbers.ntn, numbers.strn), ("NTN", "2345678-9", "0300234567801"))
        self.assertEqual(get_tax_numbers("Lead", "Somebody").ntn, "")

    def test_lead_has_no_tax_numbers(self):
        lead = frappe.get_doc(doctype="Lead", first_name="Somebody", company_name="_FBR Lead").insert()
        doc = self.document("Quotation", quotation_to="Lead", party_name=lead.name)
        rows = dict(get_document_data(doc).party.rows)
        self.assertFalse({"NTN", "CNIC", "STRN"} & set(rows))
        self.assertIn(doc.customer_name, self.render(doc))

    def test_name_and_description_of_an_item(self):
        item = self._item(f"_FBR Fan {self.company.abbr}", STANDARD)
        for description, expected in (
            ("Copper winding", (item, "Copper winding")),
            (f"{item.upper()}, copper winding", (f"{item.upper()}, copper winding", "")),
        ):
            row = {"item_code": item, "qty": 1, "rate": 5, "description": description}
            data = get_document_data(self.document("Quotation", items=[row]))
            self.assertEqual((data["items"][0].name, data["items"][0].description), expected)

    def test_text_of_a_user_is_not_html(self):
        doc = self.document("Sales Order", po_no="<script>alert(1)</script>")
        self.assertNotIn("<script>alert(1)", self.render(doc))

    def test_terms(self):
        self.assertEqual(arrange_terms(None), {"beside": "", "below": ""})
        # An empty editor is not a text.
        self.assertEqual(arrange_terms('<div class="ql-editor"><p><br></p></div>').beside, "")
        short = "<p>Pay now.</p>"
        self.assertEqual(arrange_terms(short), {"beside": short, "below": ""})
        for text in ("<p>Line</p>" * (MAX_LINES_BESIDE + 1), "x" * (MAX_LENGTH_BESIDE + 1)):
            self.assertEqual(arrange_terms(text), {"beside": "", "below": text})
        for text in (short, "<p>Goods once sold.</p>" * 20):
            page = self.render(self.document("Quotation", terms=text))
            self.assertIn(text[:10], page)

    def test_how_to_pay(self):
        self.set_company(custom_fbr_payment_details="Example Bank\nIBAN: PK00 <EXMP>")
        schedule = [
            {"due_date": add_days(nowdate(), days), "invoice_portion": 50, "description": f"Part {days}"}
            for days in (8, 30)
        ]
        doc = self.document("Sales Order", payment_schedule=schedule)
        data = get_document_data(doc)
        self.assertEqual([row.amount for row in data.payment.schedule], [118, 118])
        page = self.render(doc)
        for text in ("Part 30", "IBAN: PK00 &lt;EXMP&gt;"):
            self.assertIn(text, page)
        # That is where others pay us, not where we pay them.
        self.assertEqual(get_document_data(self.document("Purchase Order")).payment.details, "")

    def test_address_lines(self):
        self.assertEqual(
            as_lines("1 Main Road<br>\n<br>Lahore &amp; more<br>"), ["1 Main Road", "Lahore & more"]
        )
        self.assertEqual(as_lines(None), [])


class TestInvoicePaper(DocumentTestCase):
    """What an invoice says besides the particulars of FBR."""

    def test_references(self):
        doc = self.invoice(po_no="PO-9", po_date=nowdate(), due_date=add_days(nowdate(), 30), submit=True)
        self.assertEqual(
            get_fbr_print_data(doc).references,
            [
                ("Customer's Order", f"PO-9, {format_date(nowdate())}"),
                ("Due Date", format_date(add_days(nowdate(), 30))),
            ],
        )
        self.assertEqual(get_fbr_print_data(self.invoice()).references, [])

    def test_balance_of_the_customer(self):
        doc = self.invoice(submit=True)
        self.assertIsNone(get_fbr_print_data(doc).balance)
        self.set_company(custom_fbr_print_customer_balance=1)
        label, amount = get_fbr_print_data(doc).balance
        self.assertEqual((label, amount), (f"Your Total Balance on {format_date(nowdate())}", 236))
        self.assertIn("Your Total Balance", self.render(doc))
        # Not in the ledger yet.
        self.assertIsNone(get_fbr_print_data(self.invoice()).balance)

    def test_particulars_that_are_nil(self):
        page = self.render(self.invoice(submit=True))
        nil = page.split("Nil:", 1)[1].split("<", 1)[0]
        for label in ("Further Tax", "Extra Tax", "Federal Excise Duty", "Sales Tax Withheld", "Discount"):
            self.assertIn(label, nil)
        page = self.render(self.invoice(submit=True, apply_discount_on="Net Total", discount_amount=20))
        self.assertNotIn("Discount", page.split("Nil:", 1)[1].split("<", 1)[0])
        self.assertIn("Total Discount (already deducted)", page)

    def test_rounded_total(self):
        # 99.60 and 18 % of it are 117.53.
        items = [{"item_code": self.item, "qty": 1, "rate": 99.6, "item_tax_template": self.template()}]
        self.assertEqual(
            get_fbr_print_data(self.invoice(items=items, submit=True)).paid, [("Rounded Total", 118)]
        )

    def test_charges_that_fbr_does_not_get(self):
        doc = self.invoice(taxes=(("GST 18%", 18), ("Freight and Forwarding Charges", 5)), submit=True)
        data = get_fbr_print_data(doc)
        self.assertEqual(data.other_charges, [("Freight and Forwarding Charges", 10)])
        self.assertIn("Freight and Forwarding Charges", self.render(doc))

    def test_paid_after_the_invoice(self):
        doc = self.invoice(submit=True)
        doc.db_set({"redeem_loyalty_points": 1, "loyalty_amount": 36, "outstanding_amount": 200})
        points = ("Loyalty Points", 36)
        self.assertEqual(get_fbr_print_data(doc).paid, [points, ("Balance Due", 200)])
        doc.db_set("outstanding_amount", 50)
        self.assertEqual(get_fbr_print_data(doc).paid, [points, ("Settled Since", 150), ("Balance Due", 50)])
        doc.db_set("outstanding_amount", 0)
        self.assertEqual(get_fbr_print_data(doc).paid, [points, ("Settled Since", 200)])

    def test_foreign_currency(self):
        debtors = frappe.get_doc(
            doctype="Account",
            account_name="_FBR Debtors USD",
            company=self.company.name,
            parent_account=frappe.db.get_value("Account", self.account("Debtors"), "parent_account"),
            account_type="Receivable",
            account_currency="USD",
        ).insert()
        customer = self._party("Customer", f"_FBR Gulf {self.company.abbr}")
        doc = self.invoice(customer=customer, currency="USD", conversion_rate=280, debit_to=debtors.name)
        data = get_fbr_print_data(doc)
        self.assertEqual(data.foreign, {"currency": "USD", "total": 236, "rate": 280})
        self.assertEqual(data.grand_total, 66080)
        page = self.render(doc)
        self.assertIn("In USD, at PKR 280", page)
        self.assertIsNone(get_fbr_print_data(self.invoice()).foreign)

    def test_signature_only_if_there_is_one(self):
        doc = self.invoice(submit=True)
        self.assertNotIn(f"For {self.company.name}", self.render(doc))


class TestPayments(DocumentTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.supplier = cls._party("Supplier", f"_FBR Supplier {cls.company.abbr}", tax_id="3456789")
        cls.bank = frappe.get_doc(
            doctype="Account",
            account_name="_FBR Bank",
            company=cls.company.name,
            parent_account=frappe.db.get_value(
                "Account", {"company": cls.company.name, "account_type": "Bank", "is_group": 1}
            ),
            account_type="Bank",
        ).insert()

    def pay(self, kind, amount, party=None, submit=True, **values):
        accounts = {
            "Receive": (self.account("Debtors"), self.bank.name),
            "Pay": (self.bank.name, self.account("Creditors")),
            "Internal Transfer": (self.bank.name, self.account("Cash")),
        }[kind]
        party_type = {"Receive": "Customer", "Pay": "Supplier"}.get(kind)
        doc = frappe.get_doc(
            {
                "doctype": "Payment Entry",
                "payment_type": kind,
                "company": self.company.name,
                "posting_date": nowdate(),
                "party_type": party_type,
                "party": party,
                "paid_from": accounts[0],
                "paid_to": accounts[1],
                "paid_amount": amount,
                "received_amount": amount,
                "source_exchange_rate": 1,
                "target_exchange_rate": 1,
                "reference_no": "00451873",
                "reference_date": nowdate(),
                **values,
            }
        ).insert()
        return doc.submit() if submit else doc

    def test_receipt_with_tax_withheld(self):
        invoice = self.invoice(submit=True)
        doc = self.pay(
            "Receive",
            226,
            self.customer,
            references=[
                {
                    "reference_doctype": "Sales Invoice",
                    "reference_name": invoice.name,
                    "allocated_amount": 236,
                }
            ],
            deductions=[
                {
                    "account": self.account("Write Off"),
                    "cost_center": self.company.cost_center,
                    "amount": 10,
                    "description": "Income tax withheld",
                }
            ],
        )
        data = get_payment_data(doc)
        self.assertEqual((data.title, data.amount), ("PAYMENT RECEIPT", "PKR 226.00"))
        self.assertEqual(data.deductions, [("Income tax withheld", 10)])
        self.assertEqual((data.settled, data.unallocated), (236, 0))
        self.assertEqual([(row.name, row.allocated) for row in data.references], [(invoice.name, 236)])
        # Which bank account it was is nobody's business outside.
        self.assertNotIn("_FBR Bank", str(data.facts))
        page = self.render(doc)
        for text in ("PAYMENT RECEIPT", "Received From", "00451873", "Income tax withheld", invoice.name):
            self.assertIn(text, page)

    def test_voucher(self):
        doc = self.pay("Pay", 500, self.supplier, submit=False)
        data = get_payment_data(doc)
        self.assertEqual((data.title, data.notice, data.party_label), ("PAYMENT VOUCHER", "DRAFT", "Paid To"))
        self.assertEqual(dict(data.facts)["Paid From"], "_FBR Bank")
        self.assertEqual(data.signatures, ["Prepared By", "Approved By", "Received By"])
        self.assertEqual((data.unallocated, data.party.ntn), (500, "3456789"))
        self.assertIsNone(data.balance)
        self.assertIn("PAYMENT VOUCHER", self.render(doc))

    def test_transfer(self):
        doc = self.pay("Internal Transfer", 500)
        data = get_payment_data(doc)
        self.assertEqual((data.title, data.party_label, data.unallocated), ("TRANSFER VOUCHER", "", 0))
        self.assertEqual(dict(data.facts)["Paid To"], "Cash")
        self.assertIn("TRANSFER VOUCHER", self.render(doc))

    def test_advance(self):
        self.set_company(custom_fbr_print_customer_balance=1)
        data = get_payment_data(self.pay("Receive", 1000, self.customer))
        self.assertEqual(data.unallocated, 1000)
        self.assertEqual(data.balance, (f"Your Credit Balance on {format_date(nowdate())}", 1000))
