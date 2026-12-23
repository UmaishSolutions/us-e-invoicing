"""Remove what FBR said about another invoice from invoices that only copied it.

Before version 1.8, duplicates, returns and repeated invoices took over the FBR Invoice Number of
the invoice they were made from. They looked reported, and drafts among them would never have
been sent.
"""

from collections import defaultdict

import frappe
from frappe import _

from fbr_e_invoicing.api.fbr_correction import EDITED, RESULT_FIELDS
from fbr_e_invoicing.api.fbr_status import SUPPORTED_DOCTYPES


def execute():
    owners = get_owners()
    for number, invoices in get_invoices().items():
        # Without a record, the number came from another system with the first invoice.
        first = min(invoices, key=lambda invoice: invoice.creation)
        belongs_to = owners.get(number) or {(first.doctype, first.name)}
        for invoice in invoices:
            if (invoice.doctype, invoice.name) not in belongs_to and not follows_edit(invoice):
                clear(invoice.doctype, invoice.name)
                add_comment(invoice, belongs_to)
    clear_merged_invoices()


def get_owners():
    """{FBR Invoice Number: {(doctype, name)}} from the records of what FBR accepted."""
    owners = defaultdict(set)
    for log in frappe.get_all(
        "FBR Logs",
        filters={"status": "Success", "fbr_invoice_number": ["is", "set"]},
        fields=["document_type", "document_name", "fbr_invoice_number"],
    ):
        owners[log.fbr_invoice_number].add((log.document_type, log.document_name))
    return owners


def get_invoices():
    invoices = defaultdict(list)
    for doctype in SUPPORTED_DOCTYPES:
        for invoice in frappe.get_all(
            doctype,
            filters={"custom_fbr_invoice_number": ["is", "set"]},
            fields=["name", "creation", "amended_from", "custom_fbr_invoice_number"],
        ):
            invoice.doctype = doctype
            invoices[invoice.custom_fbr_invoice_number].append(invoice)
    return invoices


def follows_edit(invoice):
    """An invoice that was edited in FBR's portal goes on under the same number."""
    return bool(invoice.amended_from) and EDITED == frappe.db.get_value(
        invoice.doctype, invoice.amended_from, "custom_fbr_correction"
    )


def clear_merged_invoices():
    """ERPNext merges the sales of a shift into Sales Invoices, which are never sent themselves.
    They took over the status of a sale even if it had no number."""
    for name in frappe.get_all(
        "Sales Invoice",
        filters={"is_consolidated": 1, "custom_fbr_status": ["is", "set"]},
        pluck="name",
    ):
        if not frappe.db.exists("FBR Logs", {"document_type": "Sales Invoice", "document_name": name}):
            clear("Sales Invoice", name)


def clear(doctype, name):
    values = {**dict.fromkeys(RESULT_FIELDS), "custom_fbr_sandbox": 0}
    frappe.db.set_value(doctype, name, values, update_modified=False)


def add_comment(invoice, belongs_to):
    frappe.get_doc(invoice.doctype, invoice.name).add_comment(
        "Info",
        _("The FBR Invoice Number {0} was removed. It was only copied and belongs to {1}.").format(
            invoice.custom_fbr_invoice_number, ", ".join(sorted(name for _doctype, name in belongs_to))
        ),
    )
