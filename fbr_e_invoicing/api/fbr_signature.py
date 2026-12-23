"""Digital signature of invoices, rule 150R(4)(b) of the Sales Tax Rules.

FBR has published no signature format and its API has no field for one. What is signed
is the FBR Invoice Number, a line break and the invoice data exactly as it was sent
(both stored in FBR Logs), with SHA-256 and the Company's own certificate. The
signature is kept with the log, together with the certificate, and printed.

Under the Electronic Transactions Ordinance, 2002 (rule 150W) a certificate from an
accredited provider carries more weight than one made in-house.
"""

import base64

import frappe
from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID
from frappe import _
from frappe.utils import cstr, format_date, now_datetime

from fbr_e_invoicing.api.permissions import CERTIFICATE_FIELD, SIGNATURE_FIELD

PASSWORD_FIELD = "custom_fbr_signing_password"


def validate_certificate(doc, method=None):
    """Company validate: find a wrong password now, not when an invoice is signed."""
    if not doc.get(CERTIFICATE_FIELD):
        doc.custom_fbr_certificate_details = ""
        doc.custom_fbr_certificate_valid_until = None
        return
    if not cstr(doc.get(CERTIFICATE_FIELD)).startswith("/private/"):
        frappe.throw(_("The signing certificate holds a private key. Attach it as a private file."))
    # One that has expired since must not keep the Company from being saved.
    if not doc.has_value_changed(CERTIFICATE_FIELD) and not doc.has_value_changed(PASSWORD_FIELD):
        return
    _key, certificate = load_certificate(
        doc.get(CERTIFICATE_FIELD), doc.get_password(PASSWORD_FIELD, raise_exception=False)
    )
    _check_expiry(certificate)
    set_certificate_details(doc, certificate)


def validate_signature_image(doc, method=None):
    """Company validate: anybody on the internet could open a public file and sign with it."""
    if cstr(doc.get(SIGNATURE_FIELD)).startswith("/files/"):
        frappe.throw(_("Attach the picture of the signature as a private file."))


def set_certificate_details(doc, certificate):
    doc.custom_fbr_certificate_details = get_signer(certificate)
    doc.custom_fbr_certificate_valid_until = certificate.not_valid_after_utc.date()


def load_certificate(file_url, password):
    # No encodings: the content is binary and must not be decoded as text.
    content = frappe.get_doc("File", {"file_url": file_url}).get_content(encodings=[])
    try:
        key, certificate, _others = pkcs12.load_key_and_certificates(content, cstr(password).encode() or None)
    except ValueError:
        frappe.throw(
            _(
                "The signing certificate could not be opened. Check its password and that it is "
                "a .p12 or .pfx file."
            )
        )
    if not certificate or not isinstance(key, rsa.RSAPrivateKey | ec.EllipticCurvePrivateKey):
        frappe.throw(_("The signing certificate needs an RSA or EC private key."))
    return key, certificate


def _check_expiry(certificate):
    valid_until = certificate.not_valid_after_utc.date()
    if valid_until < now_datetime().date():
        frappe.throw(_("The signing certificate expired on {0}.").format(format_date(valid_until)))


def get_signer(certificate):
    for name in (NameOID.COMMON_NAME, NameOID.ORGANIZATION_NAME):
        if values := certificate.subject.get_attributes_for_oid(name):
            return cstr(values[0].value)
    return certificate.subject.rfc4514_string()


def _get_signed_bytes(invoice_number, request_payload):
    return f"{invoice_number}\n{request_payload}".encode()


def sign_invoice(company, invoice_number, request_payload):
    """FBR Logs values of the signature, {} if the Company has no certificate.

    FBR has accepted the invoice by now, so a signing problem must never get in the way.
    """
    try:
        row = frappe.db.get_value("Company", company, [CERTIFICATE_FIELD, "custom_fbr_enabled"], as_dict=True)
        if not (row and row.get(CERTIFICATE_FIELD) and invoice_number and request_payload):
            return {}
        password = frappe.get_cached_doc("Company", company).get_password(
            PASSWORD_FIELD, raise_exception=False
        )
        key, certificate = load_certificate(row.get(CERTIFICATE_FIELD), password)
        _check_expiry(certificate)
        data = _get_signed_bytes(invoice_number, request_payload)
        if isinstance(key, rsa.RSAPrivateKey):
            signature = key.sign(data, padding.PKCS1v15(), hashes.SHA256())
        else:
            signature = key.sign(data, ec.ECDSA(hashes.SHA256()))
        return {
            "digital_signature": base64.b64encode(signature).decode(),
            "signed_by": get_signer(certificate),
            "certificate_serial_no": format(certificate.serial_number, "x"),
            "certificate": certificate.public_bytes(serialization.Encoding.PEM).decode(),
        }
    except Exception:
        frappe.clear_last_message()
        frappe.log_error(
            title="FBR Digital Signature",
            message=f"{invoice_number} was not signed.\n\n{frappe.get_traceback()}",
        )
        return {}


@frappe.whitelist()
def verify_signature(log: str):
    """Check a stored signature against the stored invoice data."""
    doc = frappe.get_doc("FBR Logs", log)
    doc.check_permission("read")
    if not doc.digital_signature:
        frappe.throw(_("This invoice was not signed."))
    public_key = x509.load_pem_x509_certificate(doc.certificate.encode()).public_key()
    signature = base64.b64decode(doc.digital_signature)
    data = _get_signed_bytes(doc.fbr_invoice_number, doc.request_payload)
    try:
        if isinstance(public_key, rsa.RSAPublicKey):
            public_key.verify(signature, data, padding.PKCS1v15(), hashes.SHA256())
        else:
            public_key.verify(signature, data, ec.ECDSA(hashes.SHA256()))
    except InvalidSignature:
        return {"valid": False, "signed_by": doc.signed_by}
    return {"valid": True, "signed_by": doc.signed_by}
