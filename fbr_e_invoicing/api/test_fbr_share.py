from urllib.parse import parse_qs, urlsplit

import frappe
from frappe.utils import get_url

from fbr_e_invoicing.api.fbr_share import get_whatsapp_link, get_whatsapp_number
from fbr_e_invoicing.api.fbr_test_case import FBRTestCase


class TestWhatsApp(FBRTestCase):
    def test_numbers(self):
        for phone, number in (
            ("0300-1234567", "923001234567"),
            ("300 1234567", "923001234567"),
            ("+92 300 1234567", "923001234567"),
            ("0092 300 1234567", "923001234567"),
            ("923001234567", "923001234567"),
            ("042-35761234", "924235761234"),
            ("0300-1234567, 0321-7654321", "923001234567"),
            ("+971 50 1234567", "971501234567"),
            ("12", ""),
            ("", ""),
            (None, ""),
        ):
            self.assertEqual(get_whatsapp_number(phone), number, phone)

    def test_link(self):
        doc = self.invoice(submit=True, contact_mobile="0300-1234567")
        doc.db_set({"custom_fbr_invoice_number": "7654321DI1", "custom_fbr_status": "Valid"})
        address = urlsplit(get_whatsapp_link(doc.doctype, doc.name))
        self.assertEqual((address.netloc, address.path), ("wa.me", "/923001234567"))
        company, title, number, link = parse_qs(address.query)["text"][0].split("\n")
        self.assertEqual(company, self.company.name)
        self.assertIn(doc.name, title)
        self.assertIn("236.00", title)
        self.assertIn("7654321DI1", number)
        self.assertTrue(link.startswith(get_url("/Sales%20Invoice/")), link)
        # Whoever has the link can read this invoice, and no other one.
        key = parse_qs(urlsplit(link).query)["key"][0]
        other = self.invoice(submit=True)
        with self.set_user("Guest"):
            self.assertIn(doc.name, self.open(doc, key))
            for document, wrong in ((doc, "1234"), (other, key)):
                with self.assertRaises(frappe.PermissionError):
                    self.open(document, wrong)

    def test_print_of_the_link(self):
        """What FBR has recorded shows the QR code, whatever other invoices are printed with."""

        def get_format():
            text = parse_qs(urlsplit(get_whatsapp_link(doc.doctype, doc.name)).query)["text"][0]
            return parse_qs(urlsplit(text.split("\n")[-1]).query).get("format")

        doc = self.invoice(submit=True)
        self.set_default_print_format(doc.doctype, "")
        self.assertIsNone(get_format())
        doc.db_set({"custom_fbr_invoice_number": "7654321DI1", "custom_fbr_status": "Valid"})
        self.assertEqual(get_format(), ["FBR Sales Invoice"])
        self.set_default_print_format(doc.doctype, "FBR Sales Receipt")
        self.assertEqual(get_format(), ["FBR Sales Receipt"])

    def open(self, doc, key):
        from frappe.www.printview import get_context

        self.addCleanup(setattr, frappe.local, "form_dict", frappe.local.form_dict)
        frappe.local.form_dict = frappe._dict(doctype=doc.doctype, name=doc.name, key=key)
        return get_context(frappe._dict())["body"]

    def test_who_may_send_it(self):
        doc = self.invoice()
        with self.assertRaisesRegex(frappe.ValidationError, "submitted"):
            get_whatsapp_link(doc.doctype, doc.name)
        doc.submit()
        with self.set_user(self.user("Stock User")), self.assertRaises(frappe.PermissionError):
            get_whatsapp_link(doc.doctype, doc.name)
        with self.assertRaisesRegex(frappe.ValidationError, "Unsupported"):
            get_whatsapp_link("Customer", doc.customer)
