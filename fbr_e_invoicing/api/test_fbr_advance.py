import datetime
import json
from unittest.mock import patch

import frappe
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
from erpnext.controllers.sales_and_purchase_return import make_return_doc
from frappe.core.doctype.file.utils import find_file_by_url
from frappe.utils import add_months, flt, get_first_day, getdate, now_datetime, nowdate, random_string

from fbr_e_invoicing.api.build_fbr_payload import build_invoice_payload, get_not_reportable_reason
from fbr_e_invoicing.api.fbr_advance import get_open_values, make_advance_receipt_invoice
from fbr_e_invoicing.api.fbr_correction import (
    get_correction_allowance,
    get_correction_info,
    record_fbr_correction,
)
from fbr_e_invoicing.api.fbr_precheck import check_payload
from fbr_e_invoicing.api.fbr_print import get_fbr_print_data
from fbr_e_invoicing.api.fbr_rejection import correct_rejected_invoices
from fbr_e_invoicing.api.fbr_retail_price import is_offered
from fbr_e_invoicing.api.fbr_signature import verify_signature
from fbr_e_invoicing.api.fbr_test_case import FBRTestCase, fbr_answer
from fbr_e_invoicing.fbr_e_invoicing.report.fbr_invoice_status.fbr_invoice_status import (
    execute as status_report,
)
from fbr_e_invoicing.fbr_e_invoicing.report.fbr_sales_tax_report.fbr_sales_tax_report import (
    execute as sales_tax_report,
)

try:
    from erpnext.selling.doctype.sales_order.mapper import make_sales_invoice
except ImportError:  # version 16
    from erpnext.selling.doctype.sales_order.sales_order import make_sales_invoice


def make_sales_return(name):
    doc = make_return_doc("Sales Invoice", name)
    # ERPNext 16.0.0 copies the payments into the return and then refuses them.
    doc.set("advances", [])
    return doc


class TestAdvanceReceiptInvoices(FBRTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        company = cls.company.name
        cls.advance_account = (
            frappe.get_doc(
                doctype="Account",
                company=company,
                account_name="Advance Receipt Invoices",
                parent_account=frappe.db.get_value(
                    "Account", {"company": company, "account_name": "Current Liabilities"}
                ),
            )
            .insert()
            .name
        )
        frappe.db.set_value("Company", company, "custom_fbr_advance_account", cls.advance_account)
        cls.bank = frappe.db.get_value("Account", {"company": company, "account_type": "Cash"})

    def order(self, items=None, taxes=(("GST 18%", 18),), tax_rows=None):
        doc = frappe.get_doc(
            {
                "doctype": "Sales Order",
                "company": self.company.name,
                "customer": self.customer,
                "currency": "PKR",
                "transaction_date": nowdate(),
                "delivery_date": nowdate(),
                "tax_category": "SINDH",
                "items": items
                or [
                    {
                        "item_code": self.item,
                        "qty": 10,
                        "rate": 100,
                        "item_tax_template": self.template(),
                    }
                ],
                "taxes": tax_rows
                or [
                    {
                        "charge_type": "On Net Total",
                        "account_head": self.account(name),
                        "description": name,
                        "rate": rate,
                    }
                    for name, rate in taxes
                ],
            }
        ).insert()
        doc.submit()
        return doc

    def pay(self, order, amount):
        doc = get_payment_entry("Sales Order", order.name, party_amount=amount, bank_account=self.bank)
        doc.reference_no, doc.reference_date = "1", nowdate()
        doc.insert().submit()
        return doc

    def advance(self, payment, number=None):
        doc = make_advance_receipt_invoice(payment.name).insert()
        doc.submit()
        if number:
            self.process(doc, fbr_answer(number=number))
        return doc

    def final(self, order, qty=None, submit=True):
        doc = make_sales_invoice(order.name)
        if qty:
            doc.items[0].qty = qty
        doc.custom_province = "PUNJAB"
        doc.insert()
        if submit:
            doc.submit()
        return doc

    def ledger(self, *names):
        """{account name: debit - credit} of all these documents together."""
        balances = {}
        for row in frappe.get_all(
            "GL Entry",
            filters={"voucher_no": ["in", names], "is_cancelled": 0},
            fields=["account", "debit", "credit"],
        ):
            name = frappe.get_cached_value("Account", row.account, "account_name")
            balances[name] = flt(balances.get(name, 0) + row.debit - row.credit, 2)
        return {name: value for name, value in balances.items() if value}

    def test_advance_receipt_invoice(self):
        order = self.order()
        payment = self.pay(order, 472)
        doc = self.advance(payment)
        self.assertEqual((doc.net_total, doc.grand_total), (400, 472))
        self.assertEqual(doc.outstanding_amount, 0)
        self.assertEqual(doc.custom_fbr_advance_payment, payment.name)
        # Nothing is sold yet: the value waits in the liability account.
        self.assertEqual(
            self.ledger(payment.name, doc.name),
            {"Cash": 472, "Advance Receipt Invoices": -400, "GST 18%": -72},
        )
        self.assertEqual(frappe.db.get_value("Sales Order", order.name, "per_billed"), 0)

        payload = build_invoice_payload(doc)
        item = payload["items"][0]
        self.assertEqual(payload["invoiceType"], "Sale Invoice")
        self.assertEqual((item["hsCode"], item["rate"]), ("0101.2100", "18%"))
        self.assertEqual(
            (item["valueSalesExcludingST"], item["salesTaxApplicable"], item["quantity"]),
            (400, 72, 4),
        )
        self.assertEqual(check_payload(payload)[0], [])
        self.assertRaisesRegex(
            frappe.ValidationError, "Nothing of this payment", make_advance_receipt_invoice, payment.name
        )

    def test_only_companies_that_use_fbr_get_the_button(self):
        payment = self.pay(self.order(), 236)
        for enabled in (0, 1):
            self.set_company(custom_fbr_enabled=enabled)
            payment.run_method("onload")
            self.assertEqual(payment.get_onload("uses_fbr"), bool(enabled))

    def test_percentage_discount_on_the_order(self):
        order = self.order()
        order = frappe.copy_doc(order)
        order.update({"apply_discount_on": "Grand Total", "additional_discount_percentage": 10})
        order.insert().submit()
        self.assertEqual((order.net_total, order.grand_total), (900, 1062))
        advance = self.advance(self.pay(order, 531))
        self.assertEqual((advance.net_total, advance.grand_total), (450, 531))

        final = self.final(order, submit=False)
        for _again in range(2):
            self.assertEqual((final.net_total, final.discount_amount), (900, 118))
            self.assertEqual(final.grand_total, 531)
            final.save()
        # Without the advance the percentage counts again.
        used = [row.as_dict() for row in final.custom_fbr_advances]
        final.set("custom_fbr_advances", [])
        final.save()
        self.assertEqual((final.net_total, final.grand_total), (900, 1062))
        final.set("custom_fbr_advances", used)
        final.save()
        self.assertEqual((final.net_total, final.grand_total), (900, 531))
        final.submit()
        item = build_invoice_payload(final)["items"][0]
        self.assertEqual((item["valueSalesExcludingST"], item["salesTaxApplicable"]), (450, 81))

    def test_charge_added_to_the_final_invoice(self):
        """Freight that was not part of the order was not invoiced in advance either."""
        order = self.order()
        self.advance(self.pay(order, 590))
        final = self.final(order, submit=False)
        self.assertEqual(final.grand_total, 590)
        freight = {
            "charge_type": "Actual",
            "account_head": self.freight_account(),
            "description": "Freight",
            "tax_amount": 500,
            "cost_center": final.items[0].cost_center,
        }
        final.append("taxes", freight)
        for _again in range(2):
            final.save()
            self.assertEqual(len({tax.idx for tax in final.taxes}), len(final.taxes))
            self.assertEqual([tax.tax_amount for tax in final.taxes if tax.description == "Freight"], [500])
            self.assertEqual((final.net_total, final.grand_total), (1000, 1090))
        final.submit()
        item = build_invoice_payload(final)["items"][0]
        self.assertEqual((item["valueSalesExcludingST"], item["salesTaxApplicable"]), (500, 90))

    def freight_account(self):
        company = self.company.name
        return frappe.db.get_value(
            "Account", {"company": company, "account_name": ["like", "Freight%"], "is_group": 0}
        )

    def test_charge_on_the_order(self):
        """Freight of the order is invoiced in advance in part, and that part is taken off."""
        gst = {
            "charge_type": "On Net Total",
            "account_head": self.account("GST 18%"),
            "description": "GST 18%",
            "rate": 18,
        }
        freight = {
            "charge_type": "Actual",
            "account_head": self.freight_account(),
            "description": "Freight",
            "tax_amount": 500,
        }
        order = self.order(tax_rows=[gst, freight])
        self.assertEqual(order.grand_total, 1680)
        advance = self.advance(self.pay(order, 840))
        self.assertEqual((advance.net_total, advance.grand_total), (500, 840))
        final = self.final(order, submit=False)
        self.assertEqual(final.grand_total, 840)
        final.append(
            "taxes", {**freight, "description": "More freight", "cost_center": final.items[0].cost_center}
        )
        final.save()
        self.assertEqual(final.grand_total, 1340)

    def test_final_invoice_takes_advances_off(self):
        order = self.order()
        payments = [self.pay(order, 236), self.pay(order, 472)]
        first, second = (self.advance(payment, f"7654321DI{n}") for n, payment in enumerate(payments, 1))
        self.assertFalse(first.custom_fbr_previous_advance)
        self.assertEqual(second.custom_fbr_previous_advance, first.name)

        final = self.final(order)
        self.assertEqual(
            [(row.advance_invoice, row.item_code, row.value) for row in final.custom_fbr_advances],
            [(first.name, self.item, 200), (second.name, self.item, 400)],
        )
        # 1180 for the order, 708 of it already invoiced.
        self.assertEqual(final.grand_total, 472)
        self.assertEqual(sum(row.payment_amount for row in final.payment_schedule), 472)
        item = build_invoice_payload(final)["items"][0]
        self.assertEqual(
            (item["valueSalesExcludingST"], item["salesTaxApplicable"], item["quantity"]),
            (400, 72, 4),
        )
        self.assertEqual(check_payload(build_invoice_payload(final))[0], [])

        names = [doc.name for doc in (*payments, first, second, final)]
        self.assertEqual(
            self.ledger(*names),
            {"Cash": 708, "Debtors": 472, "Sales": -1000, "GST 18%": -180},
        )
        self.assertEqual(frappe.db.get_value("Sales Order", order.name, "per_billed"), 100)

        # Every document of the supply refers to the others.
        data = get_fbr_print_data(final)
        self.assertEqual(
            [row.custom_fbr_invoice_number for row in data.advance.adjusted], ["7654321DI1", "7654321DI2"]
        )
        self.assertEqual(data.grand_total, data.totals["totalValues"])
        html = frappe.get_print("Sales Invoice", final.name, "FBR Sales Invoice")
        self.assertIn("7654321DI2", html)
        html = frappe.get_print("Sales Invoice", second.name, "FBR Sales Invoice")
        for text in ("ADVANCE RECEIPT INVOICE", payments[1].name, order.name, "7654321DI1"):
            self.assertIn(text, html)

        # The sales tax report counts the supply once.
        rows = sales_tax_report({"company": self.company.name, "from_date": nowdate(), "to_date": nowdate()})[
            1
        ]
        self.assertEqual({row.name for row in rows}, {first.name, second.name, final.name})
        self.assertEqual(sum(row.value for row in rows), 1000)
        self.assertEqual(sum(row.sales_tax for row in rows), 180)
        self.assertEqual(sum(row.total for row in rows), 1180)

        # An advance that was used cannot disappear.
        first.reload()
        frappe.db.set_value("Sales Invoice", first.name, "custom_fbr_invoice_number", "")
        first.reload()
        self.assertRaises(frappe.LinkExistsError, first.cancel)

    def test_partial_deliveries_and_returns(self):
        order = self.order()
        first = self.advance(self.pay(order, 590), "7654321DI1")  # 500 + 90
        key = (first.name, self.item)

        one = self.final(order, qty=3)  # 300: covered completely
        self.assertEqual((one.grand_total, one.custom_fbr_status), (0, "Paid in Advance"))
        self.assertIn("nothing left", get_not_reportable_reason(one))
        self.assertEqual(get_open_values([first.name])[key], 200)

        two = self.final(order)  # 700, of which 200 were paid
        self.assertEqual(two.grand_total, 590)
        self.assertEqual(build_invoice_payload(two)["items"][0]["valueSalesExcludingST"], 500)
        self.assertEqual(get_open_values([first.name])[key], 0)

        note = make_sales_return(two.name)
        note.items[0].qty = -3.5
        frappe.db.set_value("UOM", note.items[0].uom, "must_be_whole_number", 0)
        note.insert().submit()
        # Half of the goods are back, with half of the advance.
        self.assertEqual(note.custom_fbr_advances[0].value, -100)
        self.assertEqual(note.grand_total, -295)
        self.assertEqual(get_open_values([first.name])[key], 100)
        item = build_invoice_payload(note)["items"][0]
        self.assertEqual((item["valueSalesExcludingST"], item["salesTaxApplicable"]), (250, 45))

        # What is left can be credited, but no more than that.
        credit = make_sales_return(first.name)
        credit.items[0].rate = 200
        self.assertRaisesRegex(frappe.ValidationError, "already taken off", credit.insert)
        credit = make_sales_return(first.name)
        credit.items[0].rate = 100
        credit.insert().submit()
        self.assertEqual(credit.items[0].custom_fbr_advance_qty, 1)
        self.assertEqual(get_open_values([first.name])[key], 0)

    def test_remaining_value_uses_the_rate_at_supply(self):
        # Rule 160(4): 100 at 18% when paid, the other 900 at 25% when supplied.
        order = self.order()
        advance = self.advance(self.pay(order, 118), "7654321DI1")
        self.assertEqual(advance.total_taxes_and_charges, 18)
        doc = make_sales_invoice(order.name)
        doc.custom_province = "PUNJAB"
        doc.items[0].item_tax_template = ""
        doc.items[0].item_tax_rate = "{}"
        doc.taxes[0].rate = 25
        doc.insert()
        item = build_invoice_payload(doc)["items"][0]
        self.assertEqual((item["valueSalesExcludingST"], item["salesTaxApplicable"]), (900, 225))
        self.assertEqual(doc.grand_total, 1125)

    def test_several_items_and_taxes(self):
        exempt = self._item(f"_FBR Exempt {random_string(5)}", "Exempt goods")
        mrp = self._item(f"_FBR MRP {random_string(5)}", "3rd Schedule Goods", custom_fbr_retail_price=150)
        zero = (
            frappe.get_doc(
                doctype="Item Tax Template",
                title="_FBR Exempt",
                company=self.company.name,
                taxes=[{"tax_type": self.account("GST 18%"), "tax_rate": 0}],
            )
            .insert()
            .name
        )
        order = self.order(
            items=[
                {"item_code": self.item, "qty": 10, "rate": 100, "item_tax_template": self.template()},
                {"item_code": exempt, "qty": 5, "rate": 40, "item_tax_template": zero},
            ],
            taxes=(("GST 18%", 18), ("Further Tax 4%", 4)),
        )
        payment = self.pay(order, flt(order.grand_total / 4, 2))
        advance = self.advance(payment, "7654321DI1")
        self.assertAlmostEqual(advance.outstanding_amount, 0, delta=0.05)
        whole = build_invoice_payload(make_invoice_without_advances(self, order))["items"]
        final = self.final(order)
        # ERPNext's split per item adds up to the taxes of the invoice, and nothing but
        # its own advance is taken off the exempt item.
        split = frappe.get_all(
            "Item Wise Tax Detail", filters={"parent": final.name}, fields=["item_row", "amount"]
        )
        self.assertAlmostEqual(sum(row.amount for row in split), final.total_taxes_and_charges, delta=0.02)
        self.assertAlmostEqual(
            sum(row.amount for row in split if row.item_row == final.items[1].name),
            200 * 0.04 * 0.75 - 200 * 0.25,
            delta=0.02,
        )
        both = [build_invoice_payload(doc)["items"] for doc in (advance, final)]
        for index, item in enumerate(whole):
            for fieldname in (
                "valueSalesExcludingST",
                "salesTaxApplicable",
                "furtherTax",
                "totalValues",
                "quantity",
            ):
                total = sum(items[index][fieldname] for items in both)
                self.assertAlmostEqual(total, item[fieldname], delta=0.03, msg=fieldname)

        # Retail price goods are taxed on their share of the retail price.
        order = self.order(
            items=[{"item_code": mrp, "qty": 4, "rate": 100, "item_tax_template": self.template()}],
            tax_rows=[
                {
                    "charge_type": "Actual",
                    "account_head": self.account("GST 18%"),
                    "description": "GST",
                    "tax_amount": 108,
                }
            ],
        )
        advance = self.advance(self.pay(order, 254), "7654321DI2")
        payload = build_invoice_payload(advance)
        item = payload["items"][0]
        self.assertEqual(
            (
                item["valueSalesExcludingST"],
                item["fixedNotifiedValueOrRetailPrice"],
                item["salesTaxApplicable"],
            ),
            (200, 300, 54),
        )
        self.assertEqual(check_payload(payload)[0], [])
        payload = build_invoice_payload(self.final(order))
        item = payload["items"][0]
        self.assertEqual(
            (
                item["valueSalesExcludingST"],
                item["fixedNotifiedValueOrRetailPrice"],
                item["salesTaxApplicable"],
            ),
            (200, 300, 54),
        )
        self.assertEqual(check_payload(payload)[0], [])

    def test_retail_price(self):
        """3rd Schedule goods: each invoice is taxed on its share of the retail price."""
        if not is_offered():
            self.skipTest("needs ERPNext 16.33")
        expensive = self._item(
            f"_FBR Expensive {random_string(5)}", "3rd Schedule Goods", custom_fbr_retail_price=2400000
        )
        rows = [
            {"item_code": item, "qty": qty, "rate": rate, "item_tax_template": self.template()}
            for item, qty, rate in ((expensive, 7, 2000000), (self.item, 3, 100))
        ]
        order = self.order(items=rows)
        self.assertEqual(order.total_taxes_and_charges, 7 * 432000 + 54)
        advance = self.advance(self.pay(order, flt(order.grand_total / 3, 2)), "7654321DI1")
        self.assertAlmostEqual(advance.outstanding_amount, 0, delta=0.05)
        whole = build_invoice_payload(make_invoice_without_advances(self, order))["items"]
        final = self.final(order)
        self.assertAlmostEqual(advance.grand_total + final.grand_total, order.grand_total, delta=0.05)

        payloads = [build_invoice_payload(doc) for doc in (advance, final)]
        for payload in payloads:
            self.assertEqual(check_payload(payload)[0], [])
        for index, item in enumerate(whole):
            for fieldname in (
                "valueSalesExcludingST",
                "fixedNotifiedValueOrRetailPrice",
                "salesTaxApplicable",
            ):
                total = sum(payload["items"][index][fieldname] for payload in payloads)
                self.assertAlmostEqual(total, item[fieldname], delta=0.05, msg=fieldname)

    def test_adjustments_are_checked(self):
        order = self.order()
        advance = self.advance(self.pay(order, 236))
        final = self.final(order, submit=False)
        # FBR has to know the advance first, or the supply would be reported short.
        self.assertIn(advance.name, get_not_reportable_reason(final))

        final.custom_fbr_advances[0].value = 300
        self.assertRaisesRegex(frappe.ValidationError, "only 200", final.save)
        final.reload()
        # Saving again does not take the advance off twice.
        final.save()
        self.assertEqual(final.grand_total, 944)
        final.items[0].qty = 1
        final.save()
        self.assertEqual((final.custom_fbr_advances[0].value, final.grand_total), (100, 0))
        final.set("custom_fbr_advances", [])
        final.save()
        self.assertEqual(final.grand_total, 118)
        # Naming only the invoice is enough.
        final.append("custom_fbr_advances", {"advance_invoice": advance.name})
        final.save()
        self.assertEqual(final.custom_fbr_advances[0].value, 100)

        other = self.final(self.order(), submit=False)
        self.assertFalse(other.custom_fbr_advances)
        other.append(
            "custom_fbr_advances",
            {"advance_invoice": self.invoice(submit=True).name, "item_code": self.item, "value": 50},
        )
        self.assertRaisesRegex(frappe.ValidationError, "not a submitted advance", other.save)

    def test_payment_without_order(self):
        order = self.order()
        payment = self.pay(order, 236)
        frappe.db.set_value("Company", self.company.name, "custom_fbr_advance_account", "")
        try:
            self.assertRaisesRegex(
                frappe.ValidationError,
                "Advance Receipt Invoice Account",
                make_advance_receipt_invoice,
                payment.name,
            )
        finally:
            frappe.db.set_value(
                "Company", self.company.name, "custom_fbr_advance_account", self.advance_account
            )

        payment = self.pay(order, 118)
        loose = frappe.copy_doc(payment)
        loose.set("references", [])
        loose.insert().submit()
        self.assertRaisesRegex(
            frappe.ValidationError, "Choose the Sales Order", make_advance_receipt_invoice, loose.name
        )
        frappe.flags.args = frappe._dict(sales_order=order.name)
        try:
            doc = make_advance_receipt_invoice(loose.name)
        finally:
            frappe.flags.args = None
        doc.insert().submit()
        self.assertEqual((doc.net_total, doc.outstanding_amount), (100, 0))

    def test_rejected_advance_is_corrected_from_the_item(self):
        doc = self.advance(self.pay(self.order(), 590))
        self.process(doc, fbr_answer("Invalid"))
        if not frappe.db.exists("HS Code", "0101.2900"):
            frappe.get_doc(doctype="HS Code", code_number="0101.2900").insert()
        frappe.db.set_value("Item", self.item, "custom_hs_code", "0101.2900")
        self.assertEqual(correct_rejected_invoices(self.item)["queued"], [doc.name])
        doc.reload()
        self.assertEqual(doc.items[0].custom_hs_code, "0101.2900")

    def test_report_lists_advances_without_invoice(self):
        order = self.order()
        payment = self.pay(order, 236)
        filters = {"company": self.company.name, "from_date": nowdate(), "to_date": nowdate()}

        def statuses():
            return {row.name: row.fbr_status for row in status_report(filters)[1]}

        self.assertEqual(statuses()[payment.name], "Advance, No Invoice")
        advance = self.advance(payment)
        self.assertNotIn(payment.name, statuses())
        self.assertEqual(statuses()[advance.name], "Not Posted")


def make_invoice_without_advances(test, order):
    doc = make_sales_invoice(order.name)
    doc.custom_province = "PUNJAB"
    doc.insert()
    doc.set("custom_fbr_advances", [])
    doc.save()
    return doc


class TestCorrectionLimit(FBRTestCase):
    def test_ten_percent_of_last_month(self):
        company = self.company.name
        old = self.invoice(submit=True)
        self.process(old, fbr_answer())
        self.assertEqual(get_correction_allowance(company).limit, 0)
        last_month = add_months(get_first_day(nowdate()), -1)
        old.db_set("posting_date", last_month)
        self.assertEqual(get_correction_allowance(company).limit, 20)

        doc = self.invoice(submit=True)
        self.process(doc, fbr_answer())
        doc.db_set("custom_fbr_datetime", now_datetime())
        info = get_correction_info(doc.doctype, doc.name)
        self.assertEqual(info["value"], 200)
        self.assertIn("20.00", info["message"])

        def correct(correction, **values):
            record_fbr_correction(
                doc.doctype, doc.name, correction, str(now_datetime()), "Wrong rate", **values
            )

        correct("Edited", corrected_value=15)
        allowance = get_correction_allowance(company)
        self.assertEqual((allowance.used, allowance.left), (15, 5))

        # Over the limit: FBR's portal decides, so it is only pointed out.
        doc = self.invoice(submit=True)
        self.process(doc, fbr_answer())
        doc.db_set("custom_fbr_datetime", now_datetime())
        frappe.clear_messages()
        correct("Cancelled")
        self.assertIn("is left this month", json.dumps(frappe.get_message_log()))
        self.assertEqual(get_correction_allowance(company).left, 0)

        # Corrections the Commissioner approved do not count.
        used = get_correction_allowance(company).used
        doc = self.invoice(submit=True)
        self.process(doc, fbr_answer())
        doc.db_set("custom_fbr_datetime", now_datetime())
        correct("Cancelled", approval_reference="CIR/1")
        self.assertEqual(get_correction_allowance(company).used, used)


def make_certificate(password, key=None, days=30):
    key = key or rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "_FBR Signer")])
    now = datetime.datetime.now(datetime.UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=60))
        .not_valid_after(now + datetime.timedelta(days=days))
        .sign(key, hashes.SHA256())
    )
    return pkcs12.serialize_key_and_certificates(
        b"fbr", key, certificate, None, serialization.BestAvailableEncryption(password.encode())
    )


class TestDigitalSignature(FBRTestCase):
    def attach(self, content, password="secret", private=1):
        file = frappe.get_doc(
            doctype="File",
            file_name=f"{random_string(8)}.p12",
            is_private=private,
            content=content,
        ).insert()
        company = frappe.get_doc("Company", self.company.name)
        company.custom_fbr_signing_certificate = file.file_url
        company.custom_fbr_signing_password = password
        company.save()
        return company

    def signed_invoice(self):
        doc = self.invoice(submit=True)
        self.process(doc, fbr_answer())
        return doc, frappe.get_last_doc("FBR Logs", {"document_name": doc.name})

    def test_accepted_invoices_are_signed(self):
        doc, log = self.signed_invoice()
        self.assertFalse(log.digital_signature)
        for key in (None, ec.generate_private_key(ec.SECP256R1())):
            company = self.attach(make_certificate("secret", key))
            self.assertEqual(company.custom_fbr_certificate_details, "_FBR Signer")
            self.assertEqual(
                getdate(company.custom_fbr_certificate_valid_until),
                (datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=30)).date(),
            )
            doc, log = self.signed_invoice()
            self.assertEqual(verify_signature(log.name), {"valid": True, "signed_by": "_FBR Signer"})
            html = frappe.get_print(doc.doctype, doc.name, "FBR Sales Invoice")
            self.assertIn("Digitally signed by _FBR Signer", html)
            log.db_set("request_payload", log.request_payload.replace("200", "100"))
            self.assertFalse(verify_signature(log.name)["valid"])

    def test_only_who_may_change_the_company_gets_the_private_key(self):
        url = self.attach(make_certificate("secret")).custom_fbr_signing_certificate
        for role, allowed in (("Accounts User", False), ("Accounts Manager", True)):
            with self.set_user(self.user(role)):
                self.assertTrue(frappe.has_permission("Company", "read", doc=self.company.name))
                self.assertEqual(bool(find_file_by_url(url)), allowed, role)
                self.assertEqual(
                    frappe.get_doc("File", {"file_url": url}).has_permission("read"), allowed, role
                )

    def test_bad_certificates_are_refused(self):
        for content, password, private, message in (
            (make_certificate("secret"), "wrong", 1, "could not be opened"),
            (make_certificate("secret", days=-1), "secret", 1, "expired"),
            (make_certificate("secret"), "secret", 0, "private file"),
        ):
            self.assertRaisesRegex(frappe.ValidationError, message, self.attach, content, password, private)

    def test_signing_never_blocks_an_accepted_invoice(self):
        self.attach(make_certificate("secret"))
        with patch("fbr_e_invoicing.api.fbr_signature.load_certificate", side_effect=OSError("gone")):
            doc, log = self.signed_invoice()
        self.assertEqual((doc.custom_fbr_status, log.status), ("Valid", "Success"))
        self.assertFalse(log.digital_signature)


class TestPrintAndOutlets(FBRTestCase):
    def test_income_tax_note(self):
        doc = self.invoice()
        company = self.company.name
        self.assertIn("section 153", get_fbr_print_data(doc).income_tax_note)
        self.assertNotIn("%", get_fbr_print_data(doc).income_tax_note)
        for values, expected in (
            ({"custom_fbr_income_tax_note": "Withhold 5.5%"}, "Withhold 5.5%"),
            ({"custom_fbr_print_income_tax_note": 0}, ""),
        ):
            frappe.db.set_value("Company", company, values)
            frappe.clear_document_cache("Company", company)
            self.assertEqual(get_fbr_print_data(doc).income_tax_note, expected)

    def test_outlet(self):
        outlet = frappe.get_doc(
            doctype="FBR Outlet",
            outlet_name=f"_FBR Shop {random_string(5)}",
            company=self.company.name,
            camera_required=1,
            recording_days=14,
        ).insert()
        self.assertEqual((outlet.status, len(outlet.to_do.split("\n"))), ("Action Needed", 4))
        outlet.update(
            {
                "software_registration_no": "SW-000042",
                "signboard_displayed": 1,
                "camera_installed": 1,
                "recording_days": 31,
            }
        )
        outlet.save()
        self.assertEqual((outlet.status, outlet.to_do), ("Ready", ""))
        html = frappe.get_print("FBR Outlet", outlet.name, "FBR Signboard")
        for text in ("Integrated with FBR", "SW-000042", "FBRLogo.png", outlet.outlet_name):
            self.assertIn(text, html)
        # The company first, then what belongs to FBR.
        self.assertLess(html.index("1 Main Road, Lahore"), html.index("FBRLogo.png"))
