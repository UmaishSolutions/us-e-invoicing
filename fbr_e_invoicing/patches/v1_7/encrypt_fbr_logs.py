import frappe

from fbr_e_invoicing.api.fbr_encryption import (
    ENCRYPTED_FIELDS,
    PREFIX,
    decrypt_text,
    encrypt_text,
)

BATCH_SIZE = 200


def execute():
    """Encrypt the records that were stored as plain text until now.

    A record is only replaced once its encrypted copy has been read back correctly.
    """
    logs = frappe.qb.DocType("FBR Logs")
    condition = None
    for fieldname in ENCRYPTED_FIELDS:
        is_plain = (logs[fieldname] != "") & logs[fieldname].not_like(f"{PREFIX}%")
        condition = is_plain if condition is None else condition | is_plain

    last_name = ""
    while True:
        rows = (
            frappe.qb.from_(logs)
            .select(logs.name, *[logs[fieldname] for fieldname in ENCRYPTED_FIELDS])
            .where(condition & (logs.name > last_name))
            .orderby(logs.name)
            .limit(BATCH_SIZE)
            .run(as_dict=True)
        )
        if not rows:
            return
        last_name = rows[-1].name
        for row in rows:
            values = {}
            for fieldname in ENCRYPTED_FIELDS:
                encrypted = encrypt_text(row[fieldname])
                if decrypt_text(encrypted) != (row[fieldname] or ""):
                    frappe.throw(f"FBR Logs {row.name}: {fieldname} could not be encrypted.")
                values[fieldname] = encrypted
            frappe.db.set_value("FBR Logs", row.name, values, update_modified=False)
        # Many large records, each batch is complete in itself.
        frappe.db.commit()  # nosemgrep
