"""Invoices that were cancelled or edited in FBR's own portal.

FBR offers no API for this. STGO 01 of 2026 lets a taxpayer cancel or edit a valid
invoice in the portal within 72 hours of its generation, afterwards only with the
approval of the Commissioner Inland Revenue. This module records that it happened, so
that the invoice in ERPNext can follow.
"""

import json

import frappe
from frappe import _
from frappe.query_builder.functions import IfNull, Sum
from frappe.utils import (
    add_months,
    add_to_date,
    cstr,
    flt,
    fmt_money,
    get_datetime,
    get_first_day,
    get_last_day,
    getdate,
    now_datetime,
)

from fbr_e_invoicing.api.build_fbr_payload import SUPPORTED_DOCTYPES

CANCELLED = "Cancelled"
EDITED = "Edited"
CORRECTION_WINDOW_HOURS = 72
# "Conditions for Invoice Cancellation", PRAL Digital Invoicing User Manual v1.6
CORRECTION_LIMIT_PERCENT = 10

RESULT_FIELDS = (
    "custom_fbr_invoice_number",
    "custom_fbr_datetime",
    "custom_fbr_status",
    "custom_fbr_response",
)
CORRECTION_FIELDS = (
    "custom_fbr_correction",
    "custom_fbr_corrected_on",
    "custom_fbr_correction_reason",
    "custom_fbr_approval_reference",
    "custom_fbr_corrected_value",
)


def get_correction_deadline(doc):
    generated_on = doc.get("custom_fbr_datetime")
    if not generated_on:
        return None
    return add_to_date(get_datetime(generated_on), hours=CORRECTION_WINDOW_HOURS)


def _get_reported_value(company, from_date, to_date):
    """Value excluding sales tax of what FBR accepted from this Company in a period."""
    total = 0.0
    for doctype in SUPPORTED_DOCTYPES:
        invoice = frappe.qb.DocType(doctype)
        item = frappe.qb.DocType(f"{doctype} Item")
        value = item.base_net_amount
        if doctype == "Sales Invoice":
            # Reported before, on advance receipt invoices.
            value = value - IfNull(item.custom_fbr_advance_value, 0) * invoice.conversion_rate
        total += flt(
            (
                frappe.qb.from_(invoice)
                .inner_join(item)
                .on(item.parent == invoice.name)
                .select(Sum(value))
                .where(invoice.company == company)
                .where((invoice.docstatus == 1) & (invoice.is_return == 0))
                .where(invoice.posting_date[from_date:to_date])
                .where(IfNull(invoice.custom_fbr_invoice_number, "") != "")
                .where(IfNull(invoice.custom_fbr_correction, "") != CANCELLED)
            ).run()[0][0]
        )
    return total


def get_correction_allowance(company, date=None):
    """How much may still be corrected in FBR's portal in the month of `date`.

    An estimate: it only knows the invoices and corrections recorded here, and PRAL's
    manual does not say whether "sales" includes tax. FBR's portal decides.
    """
    date = getdate(date)
    last_month = add_months(get_first_day(date), -1)
    sales = _get_reported_value(company, last_month, get_last_day(last_month))
    used = 0.0
    for doctype in SUPPORTED_DOCTYPES:
        used += sum(
            flt(value)
            for value in frappe.get_all(
                doctype,
                filters={
                    "company": company,
                    "custom_fbr_correction": ["is", "set"],
                    "custom_fbr_corrected_on": [
                        "between",
                        [get_first_day(date), get_last_day(date)],
                    ],
                    # Approved by the Commissioner, so outside the self-service limit.
                    "custom_fbr_approval_reference": ["is", "not set"],
                },
                pluck="custom_fbr_corrected_value",
            )
        )
    limit = flt(sales * CORRECTION_LIMIT_PERCENT / 100.0, 2)
    return frappe._dict(
        last_month_sales=flt(sales, 2),
        limit=limit,
        used=flt(used, 2),
        left=flt(max(limit - used, 0), 2),
        currency=frappe.get_cached_value("Company", company, "default_currency"),
    )


def _get_allowance_text(company, date=None):
    allowance = get_correction_allowance(company, date)

    def money(value):
        return fmt_money(value, currency=allowance.currency)

    return _(
        "FBR limits corrections to {0}% of last month's sales. By the records here that is "
        "{1}, of which {2} is used and {3} is left this month."
    ).format(
        CORRECTION_LIMIT_PERCENT,
        money(allowance.limit),
        money(allowance.used),
        money(allowance.left),
    )


@frappe.whitelist()
def get_correction_info(doctype: str, docname: str):
    """What the Record FBR Correction dialog shows before anything is recorded."""
    if doctype not in SUPPORTED_DOCTYPES:
        frappe.throw(_("Unsupported document type for FBR: {0}").format(doctype))
    doc = frappe.get_doc(doctype, docname)
    doc.check_permission("read")
    return {"message": _get_allowance_text(doc.company), "value": _get_value_at_fbr(doc)}


def _get_value_at_fbr(doc):
    advances = sum(flt(item.get("custom_fbr_advance_value")) for item in doc.items)
    return flt(abs(flt(doc.base_net_total) - advances * (flt(doc.conversion_rate) or 1)), 2)


@frappe.whitelist()
def record_fbr_correction(
    doctype: str,
    docname: str,
    correction: str,
    corrected_on: str,
    reason: str,
    approval_reference: str | None = None,
    corrected_value: float | None = None,
):
    """Record that an invoice was cancelled or edited in FBR's portal."""
    if doctype not in SUPPORTED_DOCTYPES:
        frappe.throw(_("Unsupported document type for FBR: {0}").format(doctype))
    frappe.has_permission(doctype, "cancel", doc=docname, throw=True)

    doc = frappe.get_doc(doctype, docname, for_update=True)
    reason = cstr(reason).strip()
    approval_reference = cstr(approval_reference).strip()
    if correction not in (CANCELLED, EDITED):
        frappe.throw(_("Choose whether the invoice was cancelled or edited."))
    if doc.docstatus != 1 or not doc.get("custom_fbr_invoice_number"):
        frappe.throw(_("Only submitted invoices with an FBR Invoice Number can be corrected."))
    if doc.get("custom_fbr_correction") == CANCELLED:
        frappe.throw(_("This invoice is already recorded as cancelled at FBR."))
    if doc.get("custom_fbr_correction") == EDITED:
        frappe.throw(
            _(
                "An edit of this invoice is already recorded. Cancel and amend it, and enter "
                "the details as they are at FBR now."
            )
        )
    if correction == CANCELLED and _is_replacement(doc):
        frappe.throw(_("FBR does not allow an edited invoice to be cancelled."))
    if not reason:
        frappe.throw(_("A reason is required."))

    corrected_on = get_datetime(corrected_on)
    generated_on = doc.get("custom_fbr_datetime")
    if corrected_on > now_datetime() or (
        generated_on and corrected_on < get_datetime(generated_on)
    ):
        frappe.throw(_("Corrected On must be between the FBR date of the invoice and now."))
    deadline = get_correction_deadline(doc)
    if (not deadline or corrected_on > deadline) and not approval_reference:
        frappe.throw(
            _(
                "More than {0} hours after the invoice was generated, FBR requires the "
                "Commissioner's approval. Enter its reference."
            ).format(CORRECTION_WINDOW_HOURS)
        )

    value_at_fbr = _get_value_at_fbr(doc)
    corrected_value = value_at_fbr if correction == CANCELLED else flt(corrected_value)
    if not 0 < corrected_value <= value_at_fbr:
        # Better to overstate what is used of the limit than to understate it.
        corrected_value = value_at_fbr

    values = {
        "custom_fbr_status": correction,
        "custom_fbr_correction": correction,
        "custom_fbr_corrected_on": corrected_on,
        "custom_fbr_correction_reason": reason,
        "custom_fbr_approval_reference": approval_reference,
        "custom_fbr_corrected_value": corrected_value,
    }
    frappe.db.set_value(doctype, docname, values)
    frappe.get_doc(
        {
            "doctype": "FBR Logs",
            "document_type": doctype,
            "document_name": docname,
            "status": correction,
            "submitted_at": now_datetime(),
            "fbr_invoice_number": doc.custom_fbr_invoice_number,
            "response_data": json.dumps(
                {
                    "message": f"{correction} in FBR's portal",
                    "corrected_on": cstr(corrected_on),
                    "reason": reason,
                    "approval_reference": approval_reference,
                    "corrected_value": corrected_value,
                    "recorded_by": frappe.session.user,
                },
                indent=2,
            ),
        }
    ).insert(ignore_permissions=True)
    doc.add_comment("Info", _("{0} in FBR's portal: {1}").format(_(correction), reason))

    allowance = get_correction_allowance(doc.company, corrected_on)
    if not approval_reference and allowance.used > allowance.limit:
        frappe.msgprint(
            _get_allowance_text(doc.company, corrected_on)
            + " "
            + _("Check in FBR's portal that the correction went through."),
            title=_("Over FBR's Monthly Limit"),
            indicator="orange",
        )
    return values


def _is_replacement(doc):
    """True for the amended copy that took over the FBR number of an edited invoice."""
    return bool(
        doc.get("amended_from")
        and doc.get("custom_fbr_invoice_number")
        and frappe.db.get_value(doc.doctype, doc.amended_from, "custom_fbr_invoice_number")
        == doc.get("custom_fbr_invoice_number")
    )


def reset_fbr_result_on_amend(doc, method=None):
    """An amended invoice is new to FBR, unless it follows an edit made in the portal.

    Amending copies every field, including the ones marked "no copy".
    """
    if not doc.get("amended_from"):
        return
    fields = RESULT_FIELDS + CORRECTION_FIELDS
    original = (
        frappe.db.get_value(
            doc.doctype, doc.amended_from, [*fields, "posting_date", "customer"], as_dict=True
        )
        or frappe._dict()
    )
    edited = original.custom_fbr_correction == EDITED and original.custom_fbr_invoice_number
    for fieldname in fields:
        # The correction itself stays with the original: FBR lets each item be edited
        # once, so another edit of the same invoice may follow.
        keep = edited and fieldname in RESULT_FIELDS
        doc.set(fieldname, original.get(fieldname) if keep else None)
    if edited:
        doc.set_posting_time = 1
        doc.posting_date = original.posting_date


def validate_edited_invoice(doc, method=None):
    """FBR only edits item details: number, date and buyer stay as they were."""
    if not _is_replacement(doc):
        return
    original = frappe.db.get_value(
        doc.doctype, doc.amended_from, ["posting_date", "customer"], as_dict=True
    )
    if (
        getdate(doc.posting_date) != getdate(original.posting_date)
        or doc.customer != original.customer
    ):
        frappe.throw(
            _(
                "FBR only edits item details. Date and Customer must stay the same as on {0}."
            ).format(doc.amended_from)
        )


def block_cancel_of_reported_invoice(doc, method=None):
    """FBR's record comes first: cancel or edit it there before cancelling here."""
    from fbr_e_invoicing.utils import is_fbr_enabled

    if not (is_fbr_enabled(doc.get("company")) and doc.get("custom_fbr_invoice_number")):
        return

    correction = doc.get("custom_fbr_correction")
    if correction == CANCELLED:
        return
    if correction == EDITED:
        frappe.msgprint(
            _(
                "Amend this invoice now and enter the details as edited at FBR. The "
                "amended invoice keeps the FBR Invoice Number and is not sent again."
            ),
            title=_("FBR"),
            indicator="blue",
        )
        return
    if _is_replacement(doc):
        frappe.throw(
            _(
                "FBR does not allow an edited invoice to be cancelled. If another item was "
                "edited in FBR's portal, use FBR > Record FBR Correction first."
            ),
            title=_("Cancellation Not Allowed"),
        )

    deadline = get_correction_deadline(doc)
    if deadline and deadline >= now_datetime():
        how = _(
            "If it was a genuine mistake, cancel it in FBR's portal before {0} or the end of "
            "the month, whichever is earlier."
        ).format(frappe.format(deadline, "Datetime"))
        how += " " + _get_allowance_text(doc.company)
    else:
        how = _(
            "FBR's {0} hour window has passed: apply in IRIS for the Commissioner's approval."
        ).format(CORRECTION_WINDOW_HOURS)
    frappe.throw(
        _("FBR has recorded this invoice.")
        + f" {how} "
        + _("Then use FBR > Record FBR Correction here."),
        title=_("Cancellation Not Allowed"),
    )
