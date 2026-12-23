"""What Frappe calls when something is printed: the QR code, the content of an invoice, and the
wait for FBR's answer.

Frappe imports this file for every page of the site, the login page too, and on every request.
So the rest of the app is only imported once an invoice is printed: a problem there must not
keep anybody from logging in.
"""

import base64
from io import BytesIO
from time import monotonic, sleep

import frappe
from frappe.utils import add_to_date, cint, cstr, get_datetime, now_datetime

# DI API specification v1.12, section 6: version 2 (25 x 25 modules), 1 x 1 inch.
QR_VERSION = 2
QR_QUIET_ZONE = 4
QR_SCALE = 9

# A till prints the receipt the moment a sale is completed. FBR answers a little later.
JUST_SOLD_SECONDS = 60
WAIT_SECONDS = 10
PRINT_PATHS = ("/printview", ".download_pdf")


def wait_for_answer():
    """`before_request`: a receipt printed right after the sale waits for FBR's number.

    Not in `before_print`: document hooks cannot begin a new transaction, and without one
    the request never sees what the background job has saved meanwhile.
    """
    if not frappe.request.path.endswith(PRINT_PATHS):
        return
    from fbr_e_invoicing.api.fbr_status import SUPPORTED_DOCTYPES

    doctype, name = frappe.form_dict.get("doctype"), frappe.form_dict.get("name")
    if doctype not in SUPPORTED_DOCTYPES or not name or not _is_on_its_way(doctype, name):
        return
    if not frappe.has_permission(doctype, "print", name):
        return
    stop_at = monotonic() + WAIT_SECONDS
    while _is_on_its_way(doctype, name) and monotonic() < stop_at:
        sleep(0.5)
        # Nothing has happened in this request yet, so nothing is lost.
        frappe.db.rollback()


def _is_on_its_way(doctype, name):
    """Just sold, and nothing has gone wrong yet. Otherwise the invoice is issued offline."""
    from fbr_e_invoicing.api.fbr_queue import get_pause

    item = frappe.db.get_value(
        "FBR Queue",
        {"document_type": doctype, "document_name": name},
        ["status", "failure_type", "created_at", "company"],
        as_dict=True,
    )
    return bool(
        item
        and item.status in ("Pending", "Processing")
        and not item.failure_type
        and get_datetime(item.created_at) > add_to_date(now_datetime(), seconds=-JUST_SOLD_SECONDS)
        and not get_pause(item.company)
    )


def fbr_qr_code(text):
    """QR code of an FBR Invoice Number as an <img>. Nothing leaves the server."""
    text = cstr(text).strip()
    if not text:
        return ""
    return (
        f'<img src="data:image/png;base64,{base64.b64encode(_get_qr_png(text)).decode()}" '
        'alt="FBR QR Code" '
        'style="width:1in !important; height:1in !important; max-width:none !important;">'
    )


def _get_qr_modules(text):
    import pyqrcode

    try:
        code = pyqrcode.create(text, error="M", version=QR_VERSION, mode="alphanumeric")
    except ValueError:
        # Not an FBR Invoice Number: whatever size it takes.
        code = pyqrcode.create(text, error="M")
    return code.code


def _get_qr_png(text):
    from PIL import Image

    modules = _get_qr_modules(text)
    size = len(modules)
    image = Image.new("1", (size + 2 * QR_QUIET_ZONE,) * 2, 1)
    for y, row in enumerate(modules):
        for x, dark in enumerate(row):
            if cint(dark):
                image.putpixel((x + QR_QUIET_ZONE, y + QR_QUIET_ZONE), 0)
    image = image.resize((image.width * QR_SCALE,) * 2, Image.Resampling.NEAREST)
    output = BytesIO()
    image.save(output, "PNG")
    return output.getvalue()


def get_fbr_print_data(doc):
    """Everything rule 150R(13) of the Sales Tax Rules wants on an invoice."""
    from fbr_e_invoicing.api.fbr_print_data import get_print_data

    return get_print_data(doc)
