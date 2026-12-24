"""The print formats: choosing them, their colours and the signature."""

from io import BytesIO

import frappe
from PIL import Image

from fbr_e_invoicing.api.fbr_letterhead import (
    BLACK,
    DEFAULT_COLOR,
    MIN_CONTRAST,
    WHITE,
    _get_contrast,
    get_colors,
)
from fbr_e_invoicing.api.fbr_print import get_fbr_print_data
from fbr_e_invoicing.api.fbr_print_formats import (
    PRINT_FORMATS,
    RECEIPT,
    SALES_RECEIPT,
    get_choices,
    get_default_format,
    get_receipt_format,
    get_tills_without_qr_code,
    shows_qr_code,
    use_print_formats,
    withdraw_print_formats,
)
from fbr_e_invoicing.api.fbr_test_case import FBRTestCase, fbr_answer


class TestPrintFormats(FBRTestCase):
    def set_till_doctype(self, doctype):
        frappe.db.set_single_value("POS Settings", "invoice_type", doctype)

    def till(self, **values):
        """A POS Profile, which this only reads."""
        doc = frappe.new_doc("POS Profile")
        doc.update({"name": f"_FBR Till {frappe.generate_hash(length=5)}", "company": self.company.name})
        doc.update(values)
        doc.db_insert()
        return doc.name

    def test_print_formats_exist(self):
        for doctype, print_format in [*PRINT_FORMATS.items(), ("Sales Invoice", SALES_RECEIPT)]:
            values = frappe.db.get_value(
                "Print Format", print_format, ["doc_type", "disabled", "standard"], as_dict=True
            )
            self.assertEqual(values, {"doc_type": doctype, "disabled": 0, "standard": "Yes"})

    def test_receipt_for_what_the_till_creates(self):
        for doctype, print_format in (("Sales Invoice", SALES_RECEIPT), ("POS Invoice", RECEIPT)):
            self.set_till_doctype(doctype)
            self.assertEqual(get_receipt_format(), print_format)
        doc = self.invoice(submit=True)
        self.process(doc, fbr_answer())
        page = frappe.get_print(doc.doctype, doc.name, SALES_RECEIPT, no_letterhead=1)
        for text in ("7654321DI1", "FBR QR Code", "80mm"):
            self.assertIn(text, page)

    def test_tills(self):
        self.set_till_doctype("Sales Invoice")
        self.set_default_print_format("Sales Invoice", "")
        till, own = self.till(), self.till(print_format=SALES_RECEIPT)
        self.till(disabled=1)
        names = [row.name for row in get_tills_without_qr_code(self.company.name)]
        self.assertEqual(names, [till])
        # A till without a print format of its own uses the one of the document.
        self.set_default_print_format("Sales Invoice", SALES_RECEIPT)
        self.assertEqual(get_tills_without_qr_code(self.company.name), [])
        self.assertTrue(own)

    def test_print_format_of_somebody_else(self):
        self.assertFalse(shows_qr_code(""))
        for html, shows in (("{{ doc.name }}", False), ("{{ fbr_qr_code(doc.name) }}", True)):
            name = f"_FBR {frappe.generate_hash(length=5)}"
            frappe.get_doc(
                doctype="Print Format",
                name=name,
                doc_type="Sales Invoice",
                custom_format=1,
                print_format_type="Jinja",
                html=html,
            ).insert()
            self.assertEqual(shows_qr_code(name), shows)

    def test_use_them(self):
        self.addCleanup(frappe.clear_cache)
        self.set_default_print_format("Quotation", "")
        for row in get_choices()["documents"]:
            self.assertEqual(row["print_format"], PRINT_FORMATS[row["doctype"]])
        # The browser sends lists as text.
        use_print_formats('["Quotation", "Sales Invoice"]', "[]")
        now = {row["doctype"]: row["now"] for row in get_choices()["documents"]}
        self.assertEqual((now["Quotation"], now["Sales Invoice"]), ("Pak Quotation", "FBR Sales Invoice"))
        self.assertEqual(get_default_format("Quotation"), "Pak Quotation")
        self.assertRaisesRegex(frappe.ValidationError, "no print format", use_print_formats, ["User"], [])
        with self.set_user(self.user("Accounts Manager")):
            self.assertRaises(frappe.PermissionError, get_choices)
            self.assertRaises(frappe.PermissionError, use_print_formats, ["Quotation"], [])

    def test_nothing_points_at_them_after_the_app_is_gone(self):
        till = self.till(print_format=RECEIPT)
        self.set_default_print_format("Quotation", PRINT_FORMATS["Quotation"])
        withdraw_print_formats()
        self.assertIsNone(frappe.db.get_value("POS Profile", till, "print_format"))
        self.assertFalse(
            frappe.db.exists("Property Setter", {"doc_type": "Quotation", "property": "default_print_format"})
        )


class TestColors(FBRTestCase):
    def test_everything_stays_readable(self):
        for color, on_fill, text in (
            ("#0f766e", WHITE, "#0f766e"),
            # Too light for titles on white paper.
            ("#FACC15", BLACK, BLACK),
            ("#ffffff", BLACK, BLACK),
            ("#000000", WHITE, "#000000"),
        ):
            colors = get_colors(color)
            self.assertEqual(colors, {"fill": color.lower(), "on_fill": on_fill, "text": text})
            self.assertGreaterEqual(_get_contrast(colors.fill, colors.on_fill), MIN_CONTRAST)
            self.assertGreaterEqual(_get_contrast(colors.text, WHITE), MIN_CONTRAST)
        self.assertAlmostEqual(_get_contrast("#000000", "#ffffff"), 21)

    def test_nothing_but_a_color(self):
        for color in ("", None, "red", "#fff", "#12345g", "red;} body {display: none"):
            self.assertEqual(get_colors(color).fill, DEFAULT_COLOR)

    def test_on_the_print(self):
        self.set_company(custom_fbr_print_color="#0f766e")
        doc = self.invoice()
        page = frappe.get_print(doc.doctype, doc.name, "FBR Sales Invoice", no_letterhead=1)
        self.assertIn("#0f766e", page)
        self.assertNotIn(DEFAULT_COLOR, page)


class TestSignature(FBRTestCase):
    def attach(self, **values):
        output = BytesIO()
        # Every picture has its own content, or Frappe would share the file.
        Image.effect_noise((60, 20), 50).save(output, "PNG")
        file = frappe.get_doc(
            {
                "doctype": "File",
                "file_name": f"signature-{frappe.generate_hash(length=6)}.png",
                "content": output.getvalue(),
                "is_private": 1,
                "attached_to_doctype": "Company",
                "attached_to_name": self.company.name,
                **values,
            }
        ).insert()
        self.set_company(custom_fbr_signature_image=file.file_url)
        return file

    def test_only_on_what_is_final(self):
        self.attach()
        draft, final = self.invoice(), self.invoice(submit=True)
        self.assertEqual(get_fbr_print_data(draft).signature_image, "")
        self.assertTrue(get_fbr_print_data(final).signature_image.startswith("data:image/png;base64,"))
        page = frappe.get_print(final.doctype, final.name, "FBR Sales Invoice", no_letterhead=1)
        self.assertIn(f"For {self.company.name}", page)
        final.docstatus = 2
        self.assertEqual(get_fbr_print_data(final).signature_image, "")

    def test_who_may_open_the_picture(self):
        """Most employees may read the Company. That is not enough to get its signature."""
        signature = self.attach()
        other = self.attach()
        self.set_company(custom_fbr_signature_image=signature.file_url)
        with self.set_user(self.user("Accounts User")):
            self.assertFalse(frappe.has_permission("File", doc=signature.name))
            self.assertFalse(frappe.get_doc("File", signature.name).is_downloadable())
            self.assertTrue(frappe.get_doc("File", other.name).is_downloadable())
        with self.set_user(self.user("System Manager", "Accounts Manager")):
            self.assertTrue(frappe.get_doc("File", signature.name).is_downloadable())

    def test_public_file_is_refused(self):
        file = self.attach(is_private=0)
        company = frappe.get_doc("Company", self.company.name)
        company.custom_fbr_signature_image = ""
        company.save()
        company.custom_fbr_signature_image = file.file_url
        self.assertRaisesRegex(frappe.ValidationError, "private", company.save)
