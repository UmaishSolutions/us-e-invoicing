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
    cint,
    cstr,
    flt,
    fmt_money,
    get_datetime,
    get_first_day,
    get_last_day,
    getdate,
    now_datetime,
)

from fbr_e_invoicing.api.fbr_status import SUPPORTED_DOCTYPES, get_invoice_number, get_sandbox_flag
from fbr_e_invoicing.api.permissions import check_app_permission
from fbr_e_invoicing.utils import describe_user, is_fbr_enabled

CANCELLED = "Cancelled"
EDITED = "Edited"
CORRECTION_WINDOW_HOURS = 72
# "Conditions for Invoice Cancellation", PRAL Digital Invoicing User Manual v1.6
CORRECTION_LIMIT_PERCENT = 10
# The dialog suggests the time of the user's own computer, which may be a little ahead.
CLOCK_DIFFERENCE_MINUTES = 15

RESULT_FIELDS = (
    "custom_fbr_invoice_number",
    "custom_fbr_datetime",
    "custom_fbr_status",
    "custom_fbr_response",
    "custom_fbr_sandbox",
)
CORRECTION_FIELDS = (
    "custom_fbr_correction",
    "custom_fbr_corrected_on",
    "custom_fbr_correction_reason",
    "custom_fbr_approval_reference",
    "custom_fbr_corrected_value",
)
# Cancelled in ERPNext, but still a sale for FBR. That is possible while FBR is switched off.
CANCELLED_ONLY_HERE = {
    "docstatus": 2,
    "custom_fbr_invoice_number": ["is", "set"],
    "custom_fbr_sandbox": 0,
    "custom_fbr_correction": ["is", "not set"],
}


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
                .where(IfNull(invoice.custom_fbr_sandbox, 0) == get_sandbox_flag(company))
                .where(IfNull(invoice.custom_fbr_correction, "") != CANCELLED)
            ).run()[0][0]
        )
    return total


def may_see_allowance():
    """It tells the sales of a whole month, so not everybody who may read a Company sees it."""
    return check_app_permission() and all(
        frappe.has_permission(doctype, "read") for doctype in SUPPORTED_DOCTYPES
    )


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
    # The same right as for the correction: the message tells the sales of the last month.
    doc.check_permission("cancel")
    return {"message": _get_allowance_text(doc.company), "value": _get_value_at_fbr(doc)}


def _get_value_at_fbr(doc):
    advances = sum(flt(item.get("custom_fbr_advance_value")) for item in doc.items)
    return flt(abs(flt(doc.base_net_total) - advances * (flt(doc.conversion_rate) or 1)), 2)


@frappe.whitelist(methods=["POST"])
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
    if doc.docstatus == 0 or not get_invoice_number(doc):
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

    now = now_datetime()
    corrected_on = get_datetime(corrected_on)
    if now < corrected_on < add_to_date(now, minutes=CLOCK_DIFFERENCE_MINUTES):
        corrected_on = now
    generated_on = doc.get("custom_fbr_datetime")
    if corrected_on > now or (generated_on and corrected_on < get_datetime(generated_on)):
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
    if correction == EDITED:
        _hand_over_number(doc.update(values))
    frappe.get_doc(
        {
            "doctype": "FBR Logs",
            "document_type": doctype,
            "document_name": docname,
            "company": doc.company,
            "sandbox": cint(doc.custom_fbr_sandbox),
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
                    "recorded_by": describe_user(),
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


def _hand_over_number(doc):
    """Give the number to invoices that were amended before the edit was recorded.

    Usually the invoice is amended afterwards, and `reset_fbr_result` does this.
    """
    name = doc.name
    while (
        amended := frappe.db.get_value(
            doc.doctype,
            {"amended_from": name},
            ["name", "docstatus", "customer", "custom_fbr_invoice_number"],
            as_dict=True,
        )
    ) and not amended.custom_fbr_invoice_number:
        if amended.customer != doc.customer:
            frappe.throw(
                _(
                    "{0} replaces this invoice, but has another customer. FBR only edits item details, "
                    "so it cannot be the same invoice."
                ).format(amended.name)
            )
        # In between, the edit passes through. It only counts once for the monthly limit.
        fields = RESULT_FIELDS + CORRECTION_FIELDS if amended.docstatus == 2 else RESULT_FIELDS
        values = {fieldname: doc.get(fieldname) for fieldname in fields}
        if amended.docstatus == 2:
            values["custom_fbr_corrected_value"] = 0
        elif amended.docstatus == 0:
            values.update(set_posting_time=1, posting_date=doc.posting_date)
        frappe.db.set_value(doc.doctype, amended.name, values)
        name = amended.name


def get_original_at_fbr(doc):
    """The invoice that this one was amended from, if FBR still has it as a sale."""
    name = doc.get("amended_from")
    while name:
        original = frappe.db.get_value(
            doc.doctype,
            name,
            ["amended_from", "custom_fbr_invoice_number", "custom_fbr_sandbox", "custom_fbr_correction"],
            as_dict=True,
        )
        if not original:
            return None
        # What only FBR's test system knows is no sale.
        at_fbr = original.custom_fbr_invoice_number and not cint(original.custom_fbr_sandbox)
        if at_fbr and original.custom_fbr_correction != CANCELLED:
            return name
        name = original.amended_from
    return None


def _is_replacement(doc):
    """True for the amended copy that took over the FBR number of an edited invoice."""
    return bool(
        doc.get("amended_from")
        and doc.get("custom_fbr_invoice_number")
        and frappe.db.get_value(doc.doctype, doc.amended_from, "custom_fbr_invoice_number")
        == doc.get("custom_fbr_invoice_number")
    )


def reset_fbr_result(doc, method=None):
    """`before_insert`: what FBR said about one invoice does not count for another.

    Amending, `frappe.copy_doc` and the copy made by Frappe's API take over every field,
    including the ones marked "no copy".
    """
    fields = RESULT_FIELDS + CORRECTION_FIELDS
    if not doc.get("amended_from"):
        # An imported invoice may bring the number that FBR gave it in another system.
        if not _is_unused_number(doc.get("custom_fbr_invoice_number")):
            doc.update(dict.fromkeys(fields))
        elif is_fbr_enabled(doc.company):
            from fbr_e_invoicing.api.fbr_submission import check_invoice_number

            # With a number it counts as reported. So a made-up one would hide a sale.
            check_invoice_number(doc, cstr(doc.custom_fbr_invoice_number).strip())
        return
    # An amended invoice is new to FBR, unless it follows an edit made in the portal.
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


def _is_unused_number(number):
    return bool(number) and not any(
        frappe.db.exists(doctype, {"custom_fbr_invoice_number": number}) for doctype in SUPPORTED_DOCTYPES
    )


def validate_edited_invoice(doc, method=None):
    """FBR only edits item details: number, date and buyer stay as they were."""
    if not _is_replacement(doc):
        return
    original = frappe.db.get_value(doc.doctype, doc.amended_from, ["posting_date", "customer"], as_dict=True)
    if getdate(doc.posting_date) != getdate(original.posting_date) or doc.customer != original.customer:
        frappe.throw(
            _("FBR only edits item details. Date and Customer must stay the same as on {0}.").format(
                doc.amended_from
            )
        )


def keep_fbr_result(doc, method=None):
    """`before_validate`, `before_update_after_submit` and `before_cancel`: FBR may have answered
    since `doc` was loaded. Its answer is never entered here, so what the database has is right."""
    if before := doc.get_doc_before_save():
        doc.update({fieldname: before.get(fieldname) for fieldname in RESULT_FIELDS})


def check_cancellation(doc, method=None):
    """`before_cancel`: FBR's record comes first, cancel or edit it there before cancelling here."""
    # FBR does not mind what happens to invoices that only its test system knows.
    if not doc.get("custom_fbr_invoice_number") or cint(doc.get("custom_fbr_sandbox")):
        from fbr_e_invoicing.api.fbr_queue import remove_from_queue

        remove_from_queue(doc)
        return
    if not is_fbr_enabled(doc.company):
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
        how = _("FBR's {0} hour window has passed: apply in IRIS for the Commissioner's approval.").format(
            CORRECTION_WINDOW_HOURS
        )
    frappe.throw(
        _("FBR has recorded this invoice.") + f" {how} " + _("Then use FBR > Record FBR Correction here."),
        title=_("Cancellation Not Allowed"),
    )
