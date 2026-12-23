import json

import frappe
from frappe import _
from datetime import datetime
from time import perf_counter
from frappe.utils import add_days, cint, flt, getdate, nowdate, now_datetime
import requests
from requests.exceptions import RequestException
from urllib.parse import urlparse

from fbr_e_invoicing.api.build_fbr_payload import (
    _first_item_tax_rate,
    build_invoice_payload,
    get_not_reportable_reason,
    get_note_type,
    is_adjustment_note,
)
from fbr_e_invoicing.api.fbr_advance import is_covered_by_advances
from fbr_e_invoicing.api.fbr_precheck import check_payload
from fbr_e_invoicing.api.fbr_reference import normalise_province
from fbr_e_invoicing.api.fbr_tax import SALES_TAX, get_item_taxes, has_sales_tax_row
from fbr_e_invoicing.utils import (
    get_endpoint_mode_error,
    is_fbr_enabled,
    _get_fbr_endpoint,
    _get_fbr_mode,
    _get_pral_token,
)

# Rule 22(4) of the Sales Tax Rules, DI API error 0034
NOTE_WINDOW_DAYS = 180

FBR_MODE_SANDBOX = "sandbox testing"
FBR_MODE_PRODUCTION = "production"


def is_fbr_applicable(doc):
    """True when this invoice is meant to be reported to FBR."""
    return bool(
        is_fbr_enabled(doc.get("company"))
        and cint(doc.get("custom_submit_to_fbr"))
        and not cint(doc.get("is_consolidated"))
        and not is_unreported_return(doc)
        and not is_covered_by_advances(doc)
    )


def is_unreported_return(doc):
    return is_adjustment_note(doc) and not get_note_type(doc)


def _get_payload_messages(doc):
    """(errors, warnings) from building and checking the payload without sending it."""
    try:
        payload = build_invoice_payload(doc)
    except frappe.ValidationError as e:
        return [str(e)], []

    errors, warnings = check_payload(payload)
    errors.extend(_get_tax_template_mismatches(doc))
    reason = get_not_reportable_reason(doc)
    if reason:
        warnings.append(reason)
    if get_note_type(doc):
        note_errors, note_warnings = _get_note_messages(doc)
        errors.extend(note_errors)
        warnings.extend(note_warnings)
    return errors, warnings


def _get_note_messages(doc):
    errors, warnings = [], []
    if not doc.get("custom_fbr_note_reason"):
        errors.append(_("Reason for Note is required on the FBR tab"))
    if not doc.get("return_against"):
        return errors, warnings

    original_date = frappe.db.get_value(doc.doctype, doc.return_against, "posting_date")
    # Invoices meant for FBR get today's date on submit.
    if original_date and getdate(nowdate()) > getdate(add_days(original_date, NOTE_WINDOW_DAYS)):
        warnings.append(
            _(
                "The original invoice is older than {0} days. FBR rejects such notes unless "
                "the Commissioner has extended the period."
            ).format(NOTE_WINDOW_DAYS)
        )
    other_note = frappe.db.get_value(
        doc.doctype,
        {
            "return_against": doc.return_against,
            "name": ["!=", doc.name],
            "docstatus": 1,
            "custom_fbr_invoice_number": ["is", "set"],
        },
    )
    if other_note:
        warnings.append(
            _("FBR already has the note {0} for this invoice and may reject another one.").format(
                other_note
            )
        )
    return errors, warnings


def set_note_reason_for_pos(doc, method=None):
    """The POS screen has no place to pick a reason. What it takes back are goods."""
    if cint(doc.get("is_return")) and (
        doc.doctype == "POS Invoice" or cint(doc.get("is_created_using_pos"))
    ):
        doc.custom_fbr_note_reason = doc.get("custom_fbr_note_reason") or "Return of goods"


def _get_tax_template_mismatches(doc):
    """Catch rows taxed by more than their own Item Tax Template.

    This happens when the taxes table lists several sales tax accounts, all of
    which apply on top of each other.
    """
    if not has_sales_tax_row(doc):
        return []

    messages = []
    item_taxes = get_item_taxes(doc)
    for row in doc.items:
        rate = item_taxes[row.name]["rates"].get(SALES_TAX)
        expected = _first_item_tax_rate(row.item_tax_template)
        if rate is not None and row.item_tax_template and abs(rate - expected) > 0.001:
            messages.append(
                _(
                    "Row {0}: the taxes table charges {1}% sales tax, but Item Tax "
                    "Template {2} is {3}%. Remove the sales tax rows that do not apply."
                ).format(row.idx, flt(rate, 4), row.item_tax_template, flt(expected, 4))
            )
    return messages


def _throw_or_warn(doc, errors):
    if not errors:
        # Only meaningful once the required fields are there.
        errors, warnings = _get_payload_messages(doc)
    if errors:
        frappe.throw("<br>".join(errors), title=_("FBR Validation Failed"))
    if warnings:
        frappe.msgprint("<br>".join(warnings), title=_("FBR"), indicator="orange")


def _append_company_fbr_config_errors(errors, company):
    """Check that the invoice's Company has the FBR config it needs to post."""
    if not company:
        errors.append(_("Company is required for FBR submission"))
        return

    if not _get_fbr_endpoint(company):
        errors.append(
            _("FBR API endpoint is not set on Company {0} (FBR tab)").format(company)
        )

    if not _get_pral_token(company):
        errors.append(
            _("PRAL Authorization Token is not set on Company {0} (FBR tab)").format(
                company
            )
        )

    mode_value = _get_fbr_mode(company)
    normalized = (mode_value or "").casefold()
    if normalized not in {FBR_MODE_SANDBOX, FBR_MODE_PRODUCTION}:
        display = mode_value or "blank"
        errors.append(
            _(
                "Invalid FBR Mode on Company {0} (current: {1}). "
                "Set Mode to Sandbox Testing or Production on the FBR tab."
            ).format(company, display)
        )

    endpoint_error = get_endpoint_mode_error(company)
    if endpoint_error:
        errors.append(endpoint_error)


def validate_fbr_fields(doc, method):
    """Validate FBR required fields before submitting Sales Invoice"""
    if is_fbr_applicable(doc):
        _throw_or_warn(doc, _collect_sales_invoice_errors(doc))
    elif is_fbr_enabled(doc.company) and (
        is_unreported_return(doc) or is_covered_by_advances(doc)
    ):
        frappe.msgprint(get_not_reportable_reason(doc), title=_("FBR"), indicator="orange", alert=True)


def _collect_sales_invoice_errors(doc):
    errors = []

    # Check Company-level FBR config (endpoint, token, mode)
    _append_company_fbr_config_errors(errors, getattr(doc, "company", None))

    # Check required FBR fields
    if not doc.custom_province:
        errors.append(_("Seller Province is required for FBR submission"))

    if not doc.tax_category:
        errors.append(_("Tax Category is required for FBR Invoicing"))
    elif not normalise_province(doc.tax_category):
        errors.append(
            _("Tax Category must be the buyer's province, got {0}").format(doc.tax_category)
        )

    # Validate company tax information
    if doc.company:
        company = frappe.get_doc("Company", doc.company)
        if not company.tax_id:
            errors.append(_("Company Tax ID is required for FBR submission"))

    # Validate items
    validate_fbr_items(doc, errors)
    return errors


def validate_fbr_items(doc, errors):
    """Validate FBR specific item requirements"""
    if not doc.items:
        errors.append(_("At least one item is required for FBR submission"))
        return

    missing_hs_codes = []
    missing_tax_templates = []
    missing_sale_types = []
    for idx, item in enumerate(doc.items, 1):
        # Check HS Code
        if not item.custom_hs_code:
            missing_hs_codes.append(f"Row {idx}: {item.item_name}")

        # Check Item Tax Template (version-16 behavior: presence check only)
        if not item.item_tax_template:
            missing_tax_templates.append(f"Row {idx}: {item.item_name}")

        # Check Sale Type
        if not item.custom_sale_type:
            missing_sale_types.append(f"Row {idx}: {item.item_name}")

    if missing_hs_codes:
        errors.append(
            _("Following items are missing HS Codes required for FBR:<br>{0}").format(
                "<br>".join(missing_hs_codes)
            )
        )

    if missing_tax_templates:
        errors.append(
            _(
                "Following items are missing Item Tax Templates required for FBR:<br>{0}"
            ).format("<br>".join(missing_tax_templates))
        )

    if missing_sale_types:
        errors.append(
            _("Following items are missing Sale Type required for FBR:<br>{0}").format(
                "<br>".join(missing_sale_types)
            )
        )


def _check_invoice_permission(doctype, docname, ptype):
    if doctype not in ("Sales Invoice", "POS Invoice"):
        frappe.throw(_("Unsupported document type for FBR: {0}").format(doctype))
    frappe.has_permission(doctype, ptype, doc=docname, throw=True)


@frappe.whitelist()
def validate_fbr_document(doctype: str, docname: str):
    """API method to validate a document for FBR compliance"""
    _check_invoice_permission(doctype, docname, "read")
    doc = frappe.get_doc(doctype, docname)

    if not is_fbr_enabled(getattr(doc, "company", None)):
        return {
            "valid": True,
            "errors": [],
            "warnings": [_("FBR is not enabled on Company {0}").format(doc.company)],
        }

    try:
        errors = []

        if doctype == "Sales Invoice":
            errors.extend(_collect_sales_invoice_errors(doc))
        elif doctype == "POS Invoice":
            validate_pos_invoice_fbr(doc, errors)

        payload_warnings = []
        if not errors:
            errors, payload_warnings = _get_payload_messages(doc)

        return {
            "valid": len(errors) == 0,
            "errors": errors,
            "warnings": payload_warnings + get_fbr_warnings(doc),
        }

    except Exception as e:
        return {"valid": False, "errors": [str(e)], "warnings": []}


def validate_pos_invoice_fbr(doc, errors):
    """Validate POS Invoice for FBR submission"""
    # POS Invoice specific validations
    if not doc.customer:
        errors.append(_("Customer is required for FBR submission"))

    if not doc.pos_profile:
        errors.append(_("POS Profile is required"))

    seller_company = getattr(doc, "company", "") or ""
    if doc.pos_profile:
        pos_profile = frappe.get_doc("POS Profile", doc.pos_profile)
        if not pos_profile.company:
            errors.append(_("POS Profile must have a company assigned"))
        else:
            seller_company = seller_company or pos_profile.company

    # Check Company-level FBR config (endpoint, token, mode)
    _append_company_fbr_config_errors(errors, seller_company)

    if not doc.custom_province:
        errors.append(_("Seller Province is required for FBR submission"))

    if not doc.tax_category:
        errors.append(_("Tax Category is required for FBR Invoicing"))
    elif not normalise_province(doc.tax_category):
        errors.append(
            _("Tax Category must be the buyer's province, got {0}").format(doc.tax_category)
        )

    if seller_company:
        seller_company_tax_id = frappe.db.get_value("Company", seller_company, "tax_id")
        if not seller_company_tax_id:
            errors.append(_("Seller Company Tax ID is required for FBR submission"))

    if not doc.items:
        errors.append(_("At least one item is required for FBR submission"))
        return

    missing_hs_codes = []
    missing_tax_templates = []
    missing_sale_types = []
    for idx, item in enumerate(doc.items, 1):
        if not item.custom_hs_code:
            missing_hs_codes.append(f"Row {idx}: {item.item_name}")
        if not item.item_tax_template:
            missing_tax_templates.append(f"Row {idx}: {item.item_name}")
        if not item.custom_sale_type:
            missing_sale_types.append(f"Row {idx}: {item.item_name}")

    if missing_hs_codes:
        errors.append(
            _("Following items are missing HS Codes required for FBR:<br>{0}").format(
                "<br>".join(missing_hs_codes)
            )
        )

    if missing_tax_templates:
        errors.append(
            _(
                "Following items are missing Item Tax Templates required for FBR:<br>{0}"
            ).format("<br>".join(missing_tax_templates))
        )

    if missing_sale_types:
        errors.append(
            _("Following items are missing Sale Type required for FBR:<br>{0}").format(
                "<br>".join(missing_sale_types)
            )
        )


def validate_pos_invoice_fields(doc, method=None):
    """Validate POS Invoice FBR fields using server-side hook."""
    if not is_fbr_applicable(doc):
        return

    errors = []
    validate_pos_invoice_fbr(doc, errors)
    _throw_or_warn(doc, errors)


def get_fbr_warnings(doc):
    """Get FBR warnings (non-blocking issues)"""
    warnings = []

    # Check for optimal submission timing
    current_hour = datetime.now().hour
    if current_hour < 6 or current_hour > 22:
        warnings.append(
            _("FBR API may have reduced availability outside business hours")
        )

    # Check for duplicate submission
    if hasattr(doc, "custom_fbr_invoice_number") and doc.custom_fbr_invoice_number:
        warnings.append(_("Document already submitted to FBR"))

    # Check customer payment terms
    if hasattr(doc, "payment_terms_template") and doc.payment_terms_template:
        # Could add specific warnings about payment terms affecting FBR
        pass

    return warnings


@frappe.whitelist()
def check_fbr_api_status(company: str | None = None):
    """Check if FBR API is accessible.

    The endpoint and token are read from the supplied `company` (Default
    Company when omitted). See `fbr_e_invoicing.utils._get_fbr_endpoint` and
    `_get_pral_token`.
    """
    frappe.only_for(("System Manager", "Accounts Manager"))
    try:
        api_endpoint = _get_fbr_endpoint(company)
        if not api_endpoint:
            return {
                "status": "error",
                "message": _("FBR API endpoint not configured on Company {0}").format(
                    company or _("(default)")
                ),
            }

        healthcheck_url = _resolve_healthcheck_url(api_endpoint)
        token = _get_pral_token(company)
        # These per-site knobs aren't on Setup anymore; keep sensible defaults.
        verify_ssl = True
        connect_timeout = 5.0
        read_timeout = 10.0

        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"

        start_time = perf_counter()
        response = requests.get(
            healthcheck_url,
            headers=headers,
            timeout=(connect_timeout, read_timeout),
            verify=bool(verify_ssl),
        )
        elapsed_ms = round((perf_counter() - start_time) * 1000, 2)

        response_data = {}
        try:
            response_data = response.json() if response.text else {}
        except ValueError:
            response_data = {}

        api_version = ""
        if isinstance(response_data, dict):
            api_version = str(
                response_data.get("apiVersion")
                or response_data.get("api_version")
                or ""
            )

        if response.status_code >= 400:
            return {
                "status": "error",
                "message": _("FBR API responded with HTTP {0}").format(
                    response.status_code
                ),
                "http_status_code": response.status_code,
                "api_version": api_version,
                "response_time_ms": elapsed_ms,
                "checked_url": healthcheck_url,
            }

        return {
            "status": "success",
            "message": _("FBR API is accessible"),
            "http_status_code": response.status_code,
            "api_version": api_version,
            "response_time_ms": elapsed_ms,
            "checked_url": healthcheck_url,
        }

    except RequestException as e:
        return {"status": "error", "message": f"FBR API check failed: {str(e)}"}
    except Exception as e:
        return {"status": "error", "message": f"FBR API check failed: {str(e)}"}


@frappe.whitelist()
def get_fbr_compliance_report(
    from_date: str | None = None, to_date: str | None = None
):
    """Generate FBR compliance report"""
    frappe.only_for(("System Manager", "Accounts Manager"))
    try:
        if not from_date:
            from_date = frappe.utils.add_days(frappe.utils.today(), -30)
        if not to_date:
            to_date = frappe.utils.today()

        # Get submitted invoices in date range
        submitted_invoices = frappe.db.sql(
            """
            SELECT 
                'Sales Invoice' as doctype,
                name,
                posting_date,
                customer,
                grand_total,
                custom_fbr_status,
                custom_fbr_invoice_number,
                custom_submit_to_fbr
            FROM `tabSales Invoice`
            WHERE docstatus = 1 
                AND posting_date BETWEEN %s AND %s
                AND custom_submit_to_fbr = 1
            
            UNION ALL
            
            SELECT 
                'POS Invoice' as doctype,
                name,
                posting_date,
                customer,
                grand_total,
                custom_fbr_status,
                custom_fbr_invoice_number,
                custom_submit_to_fbr
            FROM `tabPOS Invoice`
            WHERE docstatus = 1 
                AND posting_date BETWEEN %s AND %s
                AND custom_submit_to_fbr = 1
        """,
            (from_date, to_date, from_date, to_date),
            as_dict=True,
        )

        # Categorize results
        total_invoices = len(submitted_invoices)
        successful = len(
            [inv for inv in submitted_invoices if inv.custom_fbr_status == "Valid"]
        )
        invalid = len(
            [inv for inv in submitted_invoices if inv.custom_fbr_status == "Invalid"]
        )
        errors = len(
            [
                inv
                for inv in submitted_invoices
                if inv.custom_fbr_status in ["Error", "Failed"]
            ]
        )
        pending = len([inv for inv in submitted_invoices if not inv.custom_fbr_status])

        compliance_rate = (
            (successful / total_invoices * 100) if total_invoices > 0 else 0
        )

        return {
            "from_date": from_date,
            "to_date": to_date,
            "total_invoices": total_invoices,
            "successful": successful,
            "invalid": invalid,
            "errors": errors,
            "pending": pending,
            "compliance_rate": round(compliance_rate, 2),
            "invoices": submitted_invoices,
        }

    except Exception as e:
        frappe.log_error(
            f"Error generating FBR compliance report: {str(e)}", "FBR Compliance Report"
        )
        return {"error": str(e)}


def force_today_posting_date(doc, method):
    """Force posting_date/time to 'today' when submitting an invoice meant for FBR."""
    if not is_fbr_applicable(doc) or doc.get("custom_fbr_invoice_number"):
        return
    doc.set_posting_time = 1
    doc.posting_date = nowdate()
    if hasattr(doc, "posting_time"):
        doc.posting_time = now_datetime().time()


def calculate_fbr_custom_taxes(doc, method=None):
    """Populate custom_tax_rate / custom_tax_amount on each invoice row.

    Source of truth is the item_tax_template linked on the row. ERPNext
    normally fills `item_tax_rate` (native JSON map of account → rate) from
    that template during its own validate(); we read it here. If it is
    missing we fall back to reading the template rows directly so manual
    row-level template picks still work.
    """
    for item in doc.get("items") or []:
        rate = 0.0
        item_tax_rate = getattr(item, "item_tax_rate", None)
        if item_tax_rate:
            try:
                parsed = json.loads(item_tax_rate) if isinstance(item_tax_rate, str) else item_tax_rate
                rate = sum(flt(v) for v in (parsed or {}).values())
            except (ValueError, TypeError):
                rate = 0.0

        if not rate and getattr(item, "item_tax_template", None):
            rows = frappe.get_all(
                "Item Tax Template Detail",
                filters={"parent": item.item_tax_template},
                fields=["tax_rate"],
            )
            rate = sum(flt(r.tax_rate) for r in rows)

        item.custom_tax_rate = rate
        item.custom_tax_amount = flt(flt(item.amount) * rate / 100.0, 2)


def cleanup_fbr_queue_on_cancel(doc, method=None):
    """
    On successful cancellation, remove related retryable queue rows and log cancellation.

    Only Pending/Failed queue items are eligible for cleanup; Processing is intentionally
    left untouched.
    """
    try:
        queue_rows = frappe.get_all(
            "FBR Queue",
            filters={
                "document_type": doc.doctype,
                "document_name": doc.name,
                "status": ["in", ["Pending", "Failed"]],
            },
            fields=["name", "status"],
            order_by="creation asc",
            limit_page_length=0,
        )
        if not queue_rows:
            return

        deleted_rows = []
        failed_deletions = []

        for row in queue_rows:
            try:
                frappe.delete_doc("FBR Queue", row.name, ignore_permissions=True)
                deleted_rows.append({"queue_id": row.name, "status": row.status})
            except Exception as e:
                failed_deletions.append({"queue_id": row.name, "error": str(e)})
                frappe.log_error(
                    f"Failed deleting FBR Queue row {row.name} during cancel of {doc.doctype} {doc.name}: {str(e)}",
                    "FBR Cancel Queue Cleanup",
                )

        if not deleted_rows:
            return

        response_payload = {
            "message": "Invoice cancelled before FBR submission; removed related queue items.",
            "removed_queue_items": deleted_rows,
            "removed_count": len(deleted_rows),
        }
        if failed_deletions:
            response_payload["failed_deletions"] = failed_deletions

        log_doc = frappe.new_doc("FBR Logs")
        log_doc.update(
            {
                "document_type": doc.doctype,
                "document_name": doc.name,
                "status": "Cancelled",
                "submitted_at": now_datetime(),
                "response_data": json.dumps(response_payload, indent=2),
            }
        )
        log_doc.insert(ignore_permissions=True)
    except Exception as e:
        frappe.log_error(
            f"Error cleaning queue/logging cancellation for {doc.doctype} {doc.name}: {str(e)}",
            "FBR Cancel Queue Cleanup",
        )


def _resolve_healthcheck_url(api_endpoint: str) -> str:
    """Use a stable GET-able reference API endpoint for diagnostics."""
    endpoint = (api_endpoint or "").strip()
    if not endpoint:
        return "https://gw.fbr.gov.pk/pdi/v1/provinces"

    parsed = urlparse(endpoint)
    if parsed.scheme and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}/pdi/v1/provinces"

    return "https://gw.fbr.gov.pk/pdi/v1/provinces"
