"""Lists that invoices refer to: HS Codes, units, provinces, sale types and provisions of the law.

HS Codes, units and the names of more sale types come from FBR and are fetched in the background,
because the list of HS Codes is long. The others are part of the app.
"""

import frappe
import requests
from frappe import _
from frappe.utils import cint, cstr, now_datetime
from frappe.utils.background_jobs import is_job_enqueued

from fbr_e_invoicing.api.fbr_client import describe_connection_error
from fbr_e_invoicing.api.fbr_provisions import update_provisions
from fbr_e_invoicing.api.fbr_reference import PROVINCES, SALE_TYPES_URL, get_sale_type_key
from fbr_e_invoicing.utils import (
    FBR_GATEWAY,
    SETTINGS,
    can_look_up,
    get_enabled_companies,
    get_lookup_address,
    get_request_headers,
    read_data,
    resolve_company,
)

HS_CODE_URL = f"{FBR_GATEWAY}/pdi/v1/itemdesccode"
UOM_URL = f"{FBR_GATEWAY}/pdi/v1/uom"
SYNC_JOB = "fbr_master_data"

RUNNING, UP_TO_DATE, FAILED = "Running", "Up to Date", "Failed"

SALE_TYPE = "FBR Sale Type"
# What the app says about each of its own sale types, in `data/sale_types.json`
SALE_TYPE_FIELDS = (
    "scenario_id",
    "description",
    "buyer",
    "rate",
    "what_to_fill_in",
    "law",
    "input_tax",
)


class MasterDataError(frappe.ValidationError):
    pass


# ============================================================
# FIXED LISTS
# ============================================================


def create_fixed_lists():
    """Add the provinces, their tax categories, the sale types and the provisions that are missing."""
    for province in PROVINCES:
        if not frappe.db.exists("Province", province):
            frappe.get_doc(doctype="Province", name=province).insert(ignore_permissions=True)
        # The province of the customer selects the tax template of an invoice.
        if not frappe.db.exists("Tax Category", province):
            frappe.get_doc(doctype="Tax Category", title=province).insert(ignore_permissions=True)

    _update_sale_types()
    update_provisions()


def _update_sale_types():
    existing = {
        row.name: row for row in frappe.get_all(SALE_TYPE, fields=["name", "shipped", *SALE_TYPE_FIELDS])
    }
    for row in read_data("sale_types"):
        values = {"shipped": 1, **{field: row[field] for field in SALE_TYPE_FIELDS}}
        current = existing.get(row["name"])
        if not current:
            frappe.get_doc(doctype=SALE_TYPE, name=row["name"], **values).insert(ignore_permissions=True)
        elif any(cstr(current[field]) != cstr(value) for field, value in values.items()):
            frappe.db.set_value(SALE_TYPE, row["name"], values)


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
    """Fetch the lists. If one fails, the others are still updated."""
    results, failed = [], False
    for method in (sync_hs_codes, sync_uoms, sync_sale_types):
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


def sync_sale_types(rows=None):
    """Add those of FBR's sale types that the app does not know. They are switched off, because few people
    need them, and FBR's test system has no test case for them. Returns a summary."""
    from fbr_e_invoicing.api.build_fbr_payload import map_sale_type_for_payload

    if rows is None:
        rows = _fetch(SALE_TYPES_URL, timeout=30)
    names = [
        cstr(value).strip()
        for row in rows
        for key, value in row.items()
        # FBR writes it "transactioN_DESC".
        if cstr(key).upper() == "TRANSACTION_DESC" and cstr(value).strip()
    ]
    if not names:
        raise MasterDataError(_("FBR sent no sale types."))

    known = set()
    for row in frappe.get_all(SALE_TYPE, fields=["name", "scenario_id"]):
        known.add(get_sale_type_key(row.name))
        known.add(get_sale_type_key(map_sale_type_for_payload(row.name, row.scenario_id)))
    added = 0
    for name in names:
        if (key := get_sale_type_key(name)) in known:
            continue
        known.add(key)
        frappe.get_doc(
            doctype=SALE_TYPE,
            name=name,
            disabled=1,
            description=_("From FBR's list of sale types. FBR's test system has no test case for it."),
        ).insert(ignore_permissions=True)
        added += 1
    summary = _("Sale Types: {0} at FBR, {1} added.").format(len(names), added)
    return f"{summary} {_('New ones are switched off until somebody needs them.')}" if added else summary
