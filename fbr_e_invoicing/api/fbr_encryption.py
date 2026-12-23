"""Encryption of what is stored in FBR Logs, rule 150R(4)(d) of the Sales Tax Rules.

FBR names no method. This uses Frappe's own (Fernet: AES-128-CBC with an HMAC-SHA256) and
the site's `encryption_key` from site_config.json. The key is not in the database, so a
copy of the database alone does not show the invoices, and a changed record no longer
decrypts. Losing the key means losing the records: keep it with the backups.
"""

import hashlib
import json

import frappe
from frappe import _
from frappe.utils import cstr, get_datetime_str
from frappe.utils.password import decrypt, encrypt

PREFIX = "fbr1:"
ENCRYPTED_FIELDS = ("request_payload", "response_data")


class UnreadableRecordError(frappe.ValidationError):
    pass


def is_encrypted(text):
    return cstr(text).startswith(PREFIX)


def encrypt_text(text):
    text = cstr(text)
    if not text or is_encrypted(text):
        return text
    return PREFIX + encrypt(text)


def decrypt_text(text):
    text = cstr(text)
    if not is_encrypted(text):
        # Empty, or stored before records were encrypted.
        return text
    try:
        return decrypt(text[len(PREFIX) :])
    except frappe.ValidationError:
        frappe.clear_last_message()
        raise UnreadableRecordError(
            _(
                "This record cannot be decrypted. Either it was changed, or the encryption_key "
                "in site_config.json is not the one it was stored with."
            )
        ) from None


def get_record_hash(log):
    """Fingerprint of a decrypted FBR Logs record, for the seal of a closing.

    Taken from the readable text, so it stays the same if the site gets a new key.
    """
    values = [
        cstr(log.get(fieldname))
        for fieldname in (
            "name",
            "document_type",
            "document_name",
            "fbr_invoice_number",
            "status",
            "request_payload",
            "response_data",
            "digital_signature",
        )
    ]
    values.append(get_datetime_str(log.submitted_at) if log.get("submitted_at") else "")
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()
