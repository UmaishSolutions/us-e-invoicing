"""What the prints of this app show of the Company: its details at the top with a QR code of the
document, its colour, its signature and how it wants to be paid.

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
from fbr_e_invoicing.api.fbr_reference import get_tax_id_label, normalise_tax_id
from fbr_e_invoicing.api.permissions import SIGNATURE_FIELD

# Sharp at the size it is printed in, and small enough to be part of the page.
LOGO_PIXELS = 600
DEFAULT_COLOR = "#1f2937"
BLACK, WHITE = "#111111", "#ffffff"
# What the guidelines for readable web pages (WCAG) ask for in normal text.
MIN_CONTRAST = 4.5
# Keeps the QR code coarse enough for the printer of a till.
MAX_DETAIL_LENGTH = 60


def get_letterhead(doc, details, seller=None):
    """`details`: the title of the document and (label, value) pairs, for the QR code.

    `seller`: name, address and ntn as FBR has them, if that is not what the Company says today.
    """
    company = frappe.get_cached_doc("Company", doc.company)
    address = get_address("Company", company.name, doc.get("company_address") or doc.get("billing_address"))
    head = frappe._dict(
        name=company.company_name,
        address=address.text,
        # As on the invoices: without the check digit, which FBR does not want either.
        ntn=normalise_tax_id(company.tax_id),
        strn=cstr(company.get("custom_fbr_strn")),
        phone=", ".join(_get_phones(company.phone_no, address.phone)),
        online=", ".join(
            cstr(company.get(field)).strip() for field in ("email", "website") if company.get(field)
        ),
        logo=_get_picture(company, company.company_logo, may_load=doc.doctype != "FBR Incident"),
        colors=get_colors(company.get("custom_fbr_print_color")),
    )
    head.update(seller or {})
    # A sole proprietor is registered with the CNIC.
    head.ntn_label = get_tax_id_label(head.ntn)
    title, *rows = details
    head.details = _get_text(
        [("", head.name), (head.ntn_label, head.ntn), (_("STRN"), head.strn), ("", title), *rows]
    )
    head.qr_code = get_details_qr_code(head.details)
    return head


def get_missing_details(company):
    """{label: field} of what the top of a print still lacks."""
    phones = _get_phones(company.phone_no, get_address("Company", company.name).phone)
    return {
        label: field
        for label, field, value in (
            (_("Company Logo"), "company_logo", company.company_logo),
            (_("Phone No"), "phone_no", phones),
            (_("Sales Tax Registration No (STRN)"), "custom_fbr_strn", company.get("custom_fbr_strn")),
        )
        if not value
    }


def get_signature_image(doc):
    """The signature and stamp on the Company. Never on a draft or on what was cancelled."""
    if doc.docstatus != 1:
        return ""
    company = frappe.get_cached_doc("Company", doc.company)
    return _get_picture(company, company.get(SIGNATURE_FIELD), may_load=False)


def get_colors(color):
    """`fill` for areas, `on_fill` for the text on them, and `text` for titles on white paper.

    Whatever somebody chooses, everything stays readable.
    """
    fill = cstr(color).strip().lower()
    if not re.fullmatch("#[0-9a-f]{6}", fill):
        fill = DEFAULT_COLOR
    return frappe._dict(
        fill=fill,
        on_fill=max(WHITE, BLACK, key=lambda text: _get_contrast(fill, text)),
        text=fill if _get_contrast(fill, WHITE) >= MIN_CONTRAST else BLACK,
    )


def _get_contrast(one, other):
    """Between 1 (the same) and 21 (black and white), as WCAG defines it."""

    def get_luminance(color):
        parts = [int(color[start : start + 2], 16) / 255 for start in (1, 3, 5)]
        red, green, blue = (
            part / 12.92 if part <= 0.04045 else ((part + 0.055) / 1.055) ** 2.4 for part in parts
        )
        return 0.2126 * red + 0.7152 * green + 0.0722 * blue

    dark, light = sorted((get_luminance(one), get_luminance(other)))
    return (light + 0.05) / (dark + 0.05)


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


def _get_picture(company, url, may_load):
    """The logo or signature as part of the page. So it also prints if it is a private file, for a
    customer without a login, and while the network is down."""
    url = cstr(url).strip()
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
                    return _get_data_url(file.name, file.content_hash)
                except Exception:
                    # A lost or damaged file. Better a print without a picture than no print.
                    return ""
    return url if may_load else ""


@redis_cache(ttl=24 * 60 * 60)
def _get_data_url(file_name, content_hash):
    """`content_hash` is only there for the cache: the same file can get another picture."""
    # Without this, early releases of version 16 try to read a PNG or JPEG as text, and often can.
    content = frappe.get_doc("File", file_name).get_content(encodings=[])
    if isinstance(content, str):
        content = content.encode()
    if content.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"<"):
        kind, content = "svg+xml", _give_size(content)
    else:
        kind, content = _shrink(content)
    return f"data:image/{kind};base64,{base64.b64encode(content).decode()}"


def _give_size(svg):
    """Many programs save an SVG with its proportions only. A table at the top of a page then gives it no
    width at all, so it gets one here. The style of the print limits it."""
    root = re.search(rb"<svg(?=[\s>])[^>]*>", svg)
    if not root:
        return svg
    attribute = rb"""\s(width|height|viewBox)\s*=\s*["']([^"']*)["']"""
    values = {name: value.strip() for name, value in re.findall(attribute, root[0])}
    if all(values.get(name) and not values[name].endswith(b"%") for name in (b"width", b"height")):
        return svg
    try:
        width, height = [float(part) for part in re.split(rb"[\s,]+", values[b"viewBox"])[2:]]
    except (KeyError, ValueError):
        return svg
    if width <= 0 or height <= 0:
        return svg
    scale = LOGO_PIXELS / max(width, height)
    sized = re.sub(rb"""\s(?:width|height)\s*=\s*["'][^"']*["']""", b"", root[0])
    size = f'<svg width="{width * scale:.2f}" height="{height * scale:.2f}"'.encode()
    return svg.replace(root[0], sized.replace(b"<svg", size, 1), 1)


def _shrink(content):
    from PIL import Image, ImageOps

    image = Image.open(BytesIO(content))
    kind = "jpeg" if image.format == "JPEG" else "png"
    image = ImageOps.exif_transpose(image).convert("RGB" if kind == "jpeg" else "RGBA")
    image.thumbnail((LOGO_PIXELS, LOGO_PIXELS))
    output = BytesIO()
    image.save(output, kind, quality=90, optimize=True)
    return kind, output.getvalue()
