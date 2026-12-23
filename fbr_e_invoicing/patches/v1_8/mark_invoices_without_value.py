"""Version 1.8 marks invoices on which nothing has a value when they are submitted.

FBR does not accept them, so older ones would stay in the list of what FBR is missing for ever.
"""

import frappe

from fbr_e_invoicing.api.build_fbr_payload import get_status_without_value
from fbr_e_invoicing.api.fbr_setup import get_reporting_start
from fbr_e_invoicing.api.fbr_status import SUPPORTED_DOCTYPES
from fbr_e_invoicing.utils import get_enabled_companies


def execute():
    # Their value may also have been reported on advance receipt invoices.
    adjusted = frappe.get_all(
        "FBR Advance Adjustment", filters={"docstatus": 1}, pluck="parent", distinct=True
    )
    for company in get_enabled_companies():
        for doctype in SUPPORTED_DOCTYPES:
            for name in frappe.get_all(
                doctype,
                filters={
                    "company": company,
                    "docstatus": 1,
                    "posting_date": [">=", get_reporting_start(company)],
                    "custom_fbr_invoice_number": ["is", "not set"],
                },
                or_filters={"base_net_total": 0, "name": ["in", adjusted]},
                pluck="name",
            ):
                _mark(doctype, name)


def _mark(doctype, name):
    if not (status := get_status_without_value(frappe.get_doc(doctype, name))):
        return
    frappe.db.set_value(doctype, name, "custom_fbr_status", status, update_modified=False)
    frappe.db.delete("FBR Queue", {"document_type": doctype, "document_name": name})
