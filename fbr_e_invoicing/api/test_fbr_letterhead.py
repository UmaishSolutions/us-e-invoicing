import base64
import re
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import frappe
from frappe.utils import add_days, now_datetime
from PIL import Image

from fbr_e_invoicing.api import fbr_incident
from fbr_e_invoicing.api.fbr_letterhead import LOGO_PIXELS, get_letterhead, get_missing_details
from fbr_e_invoicing.api.fbr_print import get_fbr_print_data
from fbr_e_invoicing.api.fbr_setup import get_setup_steps
from fbr_e_invoicing.api.fbr_test_case import FBRTestCase, fbr_answer

NUMBER = "7000007DI1747119701593"
FBR_LOGO = "DigitalInvoicingSystemLogo.png"
OWN_WIDTH = r'style="(\{\{ own_width \}\}|width:\S+ !important)'


class TestLetterhead(FBRTestCase):
    def picture(self, kind="PNG", content=None, **values):
        if content is None:
            output = BytesIO()
            Image.new("RGB", (2 * LOGO_PIXELS, LOGO_PIXELS), "green").save(output, kind)
            content = output.getvalue()
        values = {"attached_to_doctype": "Company", "attached_to_name": self.company.name, **values}
        name = f"logo-{frappe.generate_hash(length=6)}.{kind.lower()}"
        file = frappe.get_doc(doctype="File", file_name=name, content=content, is_private=1, **values)
        return file.insert()

    def complete(self, **values):
        address = frappe.get_all(
            "Dynamic Link",
            filters={"parenttype": "Address", "link_name": self.company.name},
            pluck="parent",
        )[0]
        frappe.db.set_value("Address", address, "phone", "0300-1234567")
        self.set_company(
            **{
                "company_logo": self.picture().file_url,
                "phone_no": "042-35761234",
                "custom_fbr_strn": "3277876123456",
                "custom_fbr_software_registration_no": "SW-42",
                **values,
            }
        )

    def head(self, doc=None):
        return get_letterhead(doc or frappe._dict(doctype="FBR Closing", company=self.company.name), ["Test"])

    def test_invoice_and_receipt(self):
        self.complete()
        doc = self.invoice(submit=True)
        self.process(doc, fbr_answer(number=NUMBER))
        for print_format in ("FBR Sales Invoice", "FBR Receipt"):
            page = frappe.get_print(doc.doctype, doc.name, print_format, no_letterhead=1)
            top, bottom = page.split("SALES TAX INVOICE", 1)
            for text in (
                "data:image/png;base64",
                self.company.name,
                "1 Main Road, Lahore",
                "042-35761234, 0300-1234567",
                "1234567",
                "3277876123456",
                'alt="Details"',
            ):
                self.assertIn(text, top)
            for text in (FBR_LOGO, "FBR QR Code", NUMBER, "SW-42"):
                self.assertNotIn(text, top)
                self.assertIn(text, bottom)
            if print_format == "FBR Sales Invoice":
                self.assertRegex(top, r'class="logo"><img [^>]*style="width:auto !important')
            # Below everything else.
            self.assertLess(bottom.index("Grand Total"), bottom.index(FBR_LOGO))

    def test_details_of_an_invoice(self):
        self.complete()
        doc = self.invoice(submit=True)
        details = get_fbr_print_data(doc).letterhead.details.split("\n")
        self.assertEqual(details[:3], [self.company.name, "NTN: 1234567", "STRN: 3277876123456"])
        self.assertIn(f"Invoice No: {doc.name}", details)
        # Nobody may take it for one that FBR has.
        self.assertIn("ISSUED IN OFFLINE MODE - not yet uploaded to FBR", details)
        self.assertEqual(details[-3:], ["Value: 200.00", "Sales Tax: 36.00", "Grand Total: PKR 236.00"])

    def test_seller_as_reported(self):
        """The top says what FBR got, even if the Company has moved since."""
        doc = self.invoice(submit=True)
        self.process(doc, fbr_answer(number=NUMBER))
        frappe.db.set_value("Address", {"address_title": self.company.name}, "address_line1", "2 New Road")
        self.assertIn("1 Main Road", get_fbr_print_data(doc).letterhead.address)
        self.assertIn("2 New Road", self.head().address)

    def test_failure_report(self):
        self.complete()
        incident = frappe.get_doc(
            doctype="FBR Incident",
            company=self.company.name,
            incident_type="Operational Failure",
            started_on=add_days(now_datetime(), -1),
            description="No connection",
        ).insert()
        page = fbr_incident._render_report(incident)
        self.assertEqual(page.count("<img"), 2)
        # The PDF is also needed while nothing can be loaded, and many mail programs show no pictures.
        self.assertEqual(page.count('src="data:image/png;base64'), 2)
        self.assertNotIn("<img", fbr_incident._render_report(incident, for_email=True))
        self.set_company(company_logo="https://example.com/logo.png")
        self.assertNotIn("example.com", fbr_incident._render_report(incident))

    def test_logo(self):
        self.assertEqual(self.head().logo, "")
        for kind, start in (("PNG", "data:image/png;"), ("JPEG", "data:image/jpeg;")):
            self.set_company(company_logo=self.picture(kind).file_url)
            self.assertTrue(self.head().logo.startswith(start))
        # A picture that can also be read as text, which early releases of version 16 then do.
        output = BytesIO()
        Image.new("RGB", (3, 3), "green").save(output, "BMP")
        output.getvalue().decode("cp1252")
        self.set_company(company_logo=self.picture("BMP", output.getvalue()).file_url)
        self.assertTrue(self.head().logo.startswith("data:image/png;"))
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" width="9" height="9"><rect width="9" height="9"/></svg>'
        )
        for start in (b"", b"\xef\xbb\xbf", b"\r\n"):
            self.set_company(company_logo=self.picture("SVG", start + svg.encode()).file_url)
            self.assertTrue(self.head().logo.startswith("data:image/svg+xml;"))
        self.set_company(company_logo="https://example.com/logo.png")
        self.assertEqual(self.head().logo, "https://example.com/logo.png")

    def test_svg_without_a_size(self):
        """It has no width in a table, so the logo was missing on everything but receipts."""
        for attributes, size in (
            ('viewBox="0 0 300 100"', ("600.00", "200.00")),
            ("viewBox='0,0,30,60' width='100%' height='100%'", ("300.00", "600.00")),
            ('height="40" viewBox="0 0 24 24"', ("600.00", "600.00")),
            ('width="90mm" height="30mm" viewBox="0 0 300 100"', ("90mm", "30mm")),
            ('viewBox="0 0 0 0"', None),
            ('viewBox="none"', None),
            ("", None),
        ):
            root = f'<svg xmlns="http://www.w3.org/2000/svg" {attributes}>'
            svg = f'<?xml version="1.0"?>{root}<path stroke-width="2"/></svg>'
            self.set_company(company_logo=self.picture("SVG", svg.encode()).file_url)
            logo = base64.b64decode(self.head().logo.split(",")[1]).decode()
            sizes = dict(re.findall(r"""\s(width|height)=["']([^"']*)""", logo))
            self.assertEqual(sizes, dict(zip(("width", "height"), size, strict=True)) if size else {})
            self.assertTrue(logo.endswith('><path stroke-width="2"/></svg>'))

    def test_pictures_in_tables_have_a_width(self):
        """On the screen, Frappe makes every other one as wide as its cell. A cell that is as wide as its
        picture, like that of the logo, then shows nothing."""
        found = 0
        for path in Path(frappe.get_app_path("fbr_e_invoicing", "templates", "includes")).glob("*.html"):
            text = path.read_text()
            for picture in re.finditer("<img [^>]*>", text):
                before = text[: picture.start()]
                if before.count("<table") > before.count("</table"):
                    found += 1
                    self.assertRegex(picture[0], OWN_WIDTH, path.name)
        self.assertGreaterEqual(found, 4)

    def test_logo_that_cannot_be_used(self):
        """Not a reason to print nothing."""
        self.set_company(company_logo=self.picture(content=b"\x89PNG\r\n\x1a\n not a picture").file_url)
        self.assertEqual(self.head().logo, "")
        # A private file of somebody else is not shown to whoever edits the Company.
        other = self.picture(attached_to_doctype="Customer", attached_to_name=self.customer)
        self.set_company(company_logo=other.file_url)
        self.assertNotIn("data:", self.head().logo)

    def test_phones(self):
        address = {"address_title": self.company.name}
        for on_company, on_address, expected in (
            ("", "", ""),
            ("042-35761234", "", "042-35761234"),
            ("", "0300-1234567", "0300-1234567"),
            ("042-35761234", "0300-1234567", "042-35761234, 0300-1234567"),
            ("+92 300 1234567", "0300-1234567", "+92 300 1234567"),
        ):
            frappe.db.set_value("Address", address, "phone", on_address)
            self.set_company(phone_no=on_company)
            self.assertEqual(self.head().phone, expected)

    def test_urdu(self):
        name = "انڈس ہوم اسٹور"
        self.set_company(company_name=name)
        with patch("pyqrcode.create", side_effect=ValueError) as create:
            self.assertRaises(ValueError, self.head)
        self.assertTrue(create.call_args.args[0].startswith(name))
        self.assertEqual(create.call_args.kwargs["encoding"], "utf-8")
        self.assertIn("data:image/png", self.head().qr_code)

    def test_setup_step(self):
        company = self.company.name

        def step():
            return next(row for row in get_setup_steps(company) if row["title"] == "Header of Prints")

        self.assertFalse(step()["done"])
        self.assertIn("Company Logo, Phone No, Sales Tax Registration No (STRN)", step()["help"])
        self.complete()
        self.assertEqual(get_missing_details(frappe.get_cached_doc("Company", company)), {})
        self.assertTrue(step()["done"])
