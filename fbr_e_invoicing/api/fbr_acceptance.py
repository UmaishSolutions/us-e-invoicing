"""What happens once FBR has accepted an invoice.

Other apps can use the document event `on_fbr_accepted` of Sales Invoice and POS Invoice. In a
Notification of ERPNext it is the Event "Method" with this name. Only real invoices count, not what
FBR's test system has accepted.
"""

import frappe
from frappe import _
from frappe.core.doctype.communication.email import _make as make_communication
from frappe.utils import cint, escape_html, fmt_money, format_date, validate_email_address

from fbr_e_invoicing.api.fbr_print_formats import PRINT_FORMATS, get_default_format, shows_qr_code
from fbr_e_invoicing.api.fbr_status import get_invoice_number, is_till_sale
from fbr_e_invoicing.utils import get_company_field, is_live

EVENT = "on_fbr_accepted"


def follow_up(doctype, docname):
    """Start it as soon as the answer is saved. It never gets in the way of the answer."""
    try:
        frappe.enqueue(
            "fbr_e_invoicing.api.fbr_acceptance.run",
            queue="short",
            enqueue_after_commit=True,
            invoice_type=doctype,
            invoice=docname,
        )
    except Exception:
        frappe.log_error(title=f"FBR: nothing done after {docname}", message=frappe.get_traceback())


def run(invoice_type, invoice):
    """Background job for one accepted invoice."""
    doc = frappe.get_doc(invoice_type, invoice)
    if not is_live(doc.company) or doc.docstatus != 1 or not get_invoice_number(doc):
        return
    for step in (_tell_other_apps, email_invoice):
        try:
            step(doc)
            # The steps have nothing to do with each other.
            frappe.db.commit()  # nosemgrep
        except Exception:
            frappe.db.rollback()
            frappe.clear_last_message()
            frappe.log_error(
                title=f"FBR: {step.__name__.strip('_')} {doc.name}", message=frappe.get_traceback()
            )


def _tell_other_apps(doc):
    doc.run_method(EVENT)


# ============================================================
# EMAIL TO THE CUSTOMER
# ============================================================


def get_recipient(doc):
    """The contact of the invoice, else the address on the Customer."""
    address = doc.get("contact_email") or frappe.db.get_value("Customer", doc.customer, "email_id")
    return validate_email_address(address) if address else ""


def email_invoice(doc):
    """Send the invoice as a PDF, if the Company wants that. Returns the address."""
    if not cint(get_company_field(doc.company, "custom_fbr_email_invoices")) or is_till_sale(doc):
        return None
    recipient = get_recipient(doc)
    if not recipient:
        return None
    subject, message = _get_text(doc)
    attachment = frappe.attach_print(
        doc.doctype,
        doc.name,
        print_format=get_print_format(doc.doctype),
        doc=doc,
        lang=doc.get("language"),
        print_letterhead=False,
    )
    communication = make_communication(
        doctype=doc.doctype,
        name=doc.name,
        content=message,
        subject=subject,
        recipients=recipient,
        communication_type="Automated Message",
        send_email=False,
    )
    frappe.sendmail(
        recipients=[recipient],
        subject=subject,
        message=message,
        reference_doctype=doc.doctype,
        reference_name=doc.name,
        attachments=[attachment],
        communication=communication["name"],
    )
    return recipient


def get_print_format(doctype):
    """The default one if it has FBR's logo and QR code, else the one of this app."""
    default = get_default_format(doctype)
    return default if shows_qr_code(default) else PRINT_FORMATS[doctype]


def _get_text(doc):
    if template := get_company_field(doc.company, "custom_fbr_email_template"):
        email = frappe.get_doc("Email Template", template).get_formatted_email(doc.as_dict())
        return email["subject"], email["message"]
    lines = (
        _("Dear {0},").format(doc.customer_name),
        _("please find attached the sales tax invoice {0} of {1} for {2}.").format(
            doc.name, format_date(doc.posting_date), fmt_money(doc.grand_total, currency=doc.currency)
        ),
        _("Its FBR Invoice Number is {0}.").format(get_invoice_number(doc)),
        doc.company,
    )
    subject = _("Sales Tax Invoice {0} from {1}").format(doc.name, doc.company)
    return subject, "".join(f"<p>{escape_html(line)}</p>" for line in lines)
