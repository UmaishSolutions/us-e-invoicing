"""Lists that invoices refer to: HS Codes, units, provinces and sale types.

HS Codes and units come from FBR and are fetched in the background, because the list of
HS Codes is long. Provinces and sale types are fixed.
"""

import frappe
import requests
from frappe import _
from frappe.utils import cint, cstr, now_datetime
from frappe.utils.background_jobs import is_job_enqueued

from fbr_e_invoicing.api.fbr_client import describe_connection_error
from fbr_e_invoicing.api.fbr_reference import PROVINCES
from fbr_e_invoicing.utils import (
    FBR_GATEWAY,
    SETTINGS,
    can_look_up,
    get_enabled_companies,
    get_lookup_address,
    get_request_headers,
    resolve_company,
)

HS_CODE_URL = f"{FBR_GATEWAY}/pdi/v1/itemdesccode"
UOM_URL = f"{FBR_GATEWAY}/pdi/v1/uom"
SYNC_JOB = "fbr_master_data"

RUNNING, UP_TO_DATE, FAILED = "Running", "Up to Date", "Failed"

# The name of each sale type and FBR's sandbox scenario for it.
SALE_TYPES = {
    "Goods at standard rate (default) - Registered Buyer": "SN001",
    "Goods at standard rate (default) - Unregistered Buyer": "SN002",
    "Steel melting and re-rolling": "SN003",
    "Ship breaking": "SN004",
    "Goods at Reduced Rate": "SN005",
    "Exempt goods": "SN006",
    "Goods at zero-rate": "SN007",
    "3rd Schedule Goods": "SN008",
    "Cotton ginners": "SN009",
    "Telecommunication services": "SN010",
    "Toll Manufacturing": "SN011",
    "Petroleum Products": "SN012",
    "Electricity Supply to Retailers": "SN013",
    "Gas to CNG stations": "SN014",
    "Mobile Phones": "SN015",
    "Processing/Conversion of Goods": "SN016",
    "Goods (FED in ST Mode)": "SN017",
    "Services (FED in ST Mode)": "SN018",
    "Services": "SN019",
    "Electric Vehicle": "SN020",
    "Cement /Concrete Block": "SN021",
    "Potassium Chlorate": "SN022",
    "CNG Sales": "SN023",
    "Goods as per SRO.297(I)/2023": "SN024",
    "Non-Adjustable Supplies": "SN025",
    "Goods at standard rate (default) - End Consumer": "SN026",
    "3rd Schedule Goods - End Consumer": "SN027",
    "Goods at Reduced Rate - End Consumer": "SN028",
}


class MasterDataError(frappe.ValidationError):
    pass


# ============================================================
# FIXED LISTS
# ============================================================


def create_fixed_lists():
    """Add the provinces, their tax categories and the sale types that are missing."""
    for province in PROVINCES:
        if not frappe.db.exists("Province", province):
            frappe.get_doc(doctype="Province", name=province).insert(ignore_permissions=True)
        # The province of the customer selects the tax template of an invoice.
        if not frappe.db.exists("Tax Category", province):
            frappe.get_doc(doctype="Tax Category", title=province).insert(ignore_permissions=True)

    existing = dict(frappe.get_all("FBR Sale Type", fields=["name", "scenario_id"], as_list=True))
    for sale_type, scenario in SALE_TYPES.items():
        if sale_type not in existing:
            frappe.get_doc(doctype="FBR Sale Type", name=sale_type, scenario_id=scenario).insert(
                ignore_permissions=True
            )
        elif existing[sale_type] != scenario:
            frappe.db.set_value("FBR Sale Type", sale_type, "scenario_id", scenario)


# ============================================================
# LISTS FROM FBR
# ============================================================


@frappe.whitelist(methods=["POST"])
def start_sync():
    """Fetch FBR's lists in the background. The result appears on FBR E-Invoicing Setup."""
    frappe.only_for("System Manager")
    if not get_company_with_token():
        frappe.throw(
            _(
                "Enter a token on the FBR tab of a Company first. If a licensed integrator gave it to you, "
                "FBR Integrator also needs its Address for Lookups."
            )
        )
    if is_job_enqueued(SYNC_JOB):
        return
    _save_result(RUNNING, _("Fetching the lists from FBR. This can take a minute."))
    _enqueue_sync()


def sync_weekly():
    if get_company_with_token():
        _enqueue_sync()


def _enqueue_sync():
    frappe.enqueue(
        "fbr_e_invoicing.master_data.sync",
        queue="long",
        job_id=SYNC_JOB,
        deduplicate=True,
        enqueue_after_commit=True,
    )


def sync():
    """Fetch both lists. If one fails, the other is still updated."""
    results, failed = [], False
    for method in (sync_hs_codes, sync_uoms):
        try:
            results.append(method())
        except MasterDataError as error:
            failed = True
            results.append(str(error))
        except Exception as error:
            failed = True
            results.append(str(error))
            frappe.log_error(title="FBR Master Data", message=frappe.get_traceback())
    _save_result(FAILED if failed else UP_TO_DATE, "\n".join(results))


def _save_result(status, message):
    values = {"master_data_status": status, "master_data_message": message}
    if status == UP_TO_DATE:
        values["master_data_synced_on"] = now_datetime()
    frappe.db.set_single_value(SETTINGS, values)
    # Forms that are open show the result by themselves.
    frappe.get_doc(SETTINGS).notify_update()


def get_company_with_token():
    """FBR's lists are the same for everybody, so any Company with a token will do."""
    for company in dict.fromkeys([resolve_company(), *get_enabled_companies()]):
        if company and can_look_up(company):
            return company


def _fetch(url, timeout):
    company = get_company_with_token()
    if not company:
        raise MasterDataError(
            _("No Company can ask FBR for them: a token or an Address for Lookups is missing.")
        )
    try:
        response = requests.get(
            get_lookup_address(url, company), headers=get_request_headers(company), timeout=timeout
        )
        response.raise_for_status()
        rows = response.json()
    except requests.HTTPError as error:
        code = error.response.status_code if error.response is not None else ""
        if code in (401, 403):
            raise MasterDataError(_("Company {0}: FBR refused the token.").format(company)) from error
        raise MasterDataError(_("FBR answered with error {0}.").format(code)) from error
    except ValueError as error:
        raise MasterDataError(_("FBR's answer could not be read.")) from error
    except requests.RequestException as error:
        reason = describe_connection_error(error)
        raise MasterDataError(_("FBR could not be reached: {0}").format(reason)) from error
    if not isinstance(rows, list):
        raise MasterDataError(_("FBR's answer could not be read."))
    return [row for row in rows if isinstance(row, dict)]


def sync_hs_codes(rows=None):
    """Add new HS Codes and update changed descriptions. Returns a summary."""
    if rows is None:
        rows = _fetch(HS_CODE_URL, timeout=120)
    codes = {
        cstr(row.get("hS_CODE")).strip(): cstr(row.get("description")).strip()
        for row in rows
        if cstr(row.get("hS_CODE")).strip()
    }
    if not codes:
        raise MasterDataError(_("FBR sent no HS Codes."))

    existing = dict(frappe.get_all("HS Code", fields=["name", "description"], as_list=True))
    added = [code for code in codes if code not in existing]
    changed = [code for code in codes if code in existing and codes[code] != cstr(existing[code])]
    now = now_datetime()
    user = frappe.session.user
    frappe.db.bulk_insert(
        "HS Code",
        ["name", "code_number", "description", "creation", "modified", "owner", "modified_by"],
        [(code, code, codes[code], now, now, user, user) for code in added],
        ignore_duplicates=True,
    )
    for code in changed:
        frappe.db.set_value("HS Code", code, "description", codes[code], update_modified=False)
    return _("HS Codes: {0} at FBR, {1} added, {2} changed.").format(len(codes), len(added), len(changed))


def sync_uoms(rows=None):
    """Add FBR's units and note how FBR spells them. Returns a summary."""
    if rows is None:
        rows = _fetch(UOM_URL, timeout=30)
    units = {}
    for row in rows:
        name = cstr(row.get("description")).strip()
        if name:
            units.setdefault(name.casefold(), name)
    if not units:
        raise MasterDataError(_("FBR sent no units of measure."))

    existing = {
        row.uom_name.casefold(): row
        for row in frappe.get_all("UOM", fields=["name", "uom_name", "enabled", "custom_fbr_uom"])
    }
    added = enabled = 0
    for key, name in units.items():
        unit = existing.get(key)
        if not unit:
            frappe.get_doc(doctype="UOM", uom_name=name, enabled=1, custom_fbr_uom=name).insert(
                ignore_permissions=True
            )
            added += 1
            continue
        if cstr(unit.custom_fbr_uom).strip():
            # Known already. What somebody has entered there or switched off since stays that way.
            continue
        enabled += not cint(unit.enabled)
        frappe.db.set_value("UOM", unit.name, {"custom_fbr_uom": name, "enabled": 1})
    return _("Units: {0} at FBR, {1} added, {2} enabled.").format(len(units), added, enabled)
