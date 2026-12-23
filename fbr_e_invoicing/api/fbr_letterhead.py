"""The top of every print of this app: the company, and a QR code with the details of the document.

What belongs to FBR (its logo, its QR code and its numbers) stands at the bottom. Rule 150R(13)
asks for these, but names no place for them.
"""

import base64
import re
from io import BytesIO

import frappe
from frappe import _
from frappe.utils import cstr
from frappe.utils.caching import redis_cache

from fbr_e_invoicing.api.build_fbr_payload import get_address
from fbr_e_invoicing.api.fbr_print import get_details_qr_code

# Sharp at the size it is printed in, and small enough to be part of the page.
LOGO_PIXELS = 600
# Keeps the QR code coarse enough for the printer of a till.
MAX_DETAIL_LENGTH = 60


def get_letterhead(doc, details, seller=None):
    """`details`: the title of the document and (label, value) pairs, for the QR code.

    `seller`: name, address and ntn as FBR has them, if that is not what the Company says today.
    """
    company = frappe.get_cached_doc("Company", doc.company)
    address = get_address("Company", company.name, doc.get("company_address"))
    head = frappe._dict(
        name=company.company_name,
        address=address.text,
        ntn=cstr(company.tax_id),
        strn=cstr(company.get("custom_fbr_strn")),
        phone=", ".join(_get_phones(company.phone_no, address.phone)),
        logo=_get_logo(company, may_load=doc.doctype != "FBR Incident"),
    )
    head.update(seller or {})
    title, *rows = details
    head.details = _get_text(
        [("", head.name), (_("NTN"), head.ntn), (_("STRN"), head.strn), ("", title), *rows]
    )
    head.qr_code = get_details_qr_code(head.details)
    return head


def get_missing_details(company):
    """Labels of what the top of a print still lacks."""
    phones = _get_phones(company.phone_no, get_address("Company", company.name).phone)
    return [
        label
        for label, value in (
            (_("Company Logo"), company.company_logo),
            (_("Phone No"), phones),
            (_("Sales Tax Registration No (STRN)"), company.get("custom_fbr_strn")),
        )
        if not value
    ]


def _get_text(rows):
    lines = []
    for label, value in rows:
        value = " ".join(cstr(value).split())[:MAX_DETAIL_LENGTH]
        if value:
            lines.append(f"{label}: {value}" if label else value)
    return "\n".join(lines)


def _get_phones(*numbers):
    """Telephone and mobile number: the one on the Company, and the one on its address."""
    phones = {}
    for number in numbers:
        number = cstr(number).strip()
        # +92 300 1234567 and 0300-1234567 are the same.
        if digits := re.sub(r"\D", "", number)[-9:]:
            phones.setdefault(digits, number)
    return list(phones.values())


def _get_logo(company, may_load):
    """The logo as part of the page. So it also prints if it is a private file, for a customer
    without a login, and while the network is down."""
    url = cstr(company.company_logo).strip()
    if url.startswith(("/files/", "/private/files/")):
        for file in frappe.get_all(
            "File",
            filters={"file_url": url},
            fields=["name", "content_hash", "is_private", "attached_to_doctype", "attached_to_name"],
        ):
            # Whoever edits the Company must not get to see somebody else's private file.
            attached_to = (file.attached_to_doctype, file.attached_to_name)
            if not file.is_private or attached_to == ("Company", company.name):
                try:
                    return _embed_logo(file.name, file.content_hash)
                except Exception:
                    # A lost or damaged file. Better a print without a logo than no print.
                    return ""
    return url if may_load else ""


@redis_cache(ttl=24 * 60 * 60)
def _embed_logo(file_name, content_hash):
    """`content_hash` is only there for the cache: another picture is another logo."""
    content = frappe.get_doc("File", file_name).get_content()
    # Frappe returns text as text, and an SVG is one.
    if isinstance(content, str):
        kind, content = "svg+xml", content.encode()
    else:
        kind, content = _shrink(content)
    return f"data:image/{kind};base64,{base64.b64encode(content).decode()}"


def _shrink(content):
    from PIL import Image, ImageOps

    image = Image.open(BytesIO(content))
    kind = "jpeg" if image.format == "JPEG" else "png"
    image = ImageOps.exif_transpose(image).convert("RGB" if kind == "jpeg" else "RGBA")
    image.thumbnail((LOGO_PIXELS, LOGO_PIXELS))
    output = BytesIO()
    image.save(output, kind, quality=90, optimize=True)
    return kind, output.getvalue()
