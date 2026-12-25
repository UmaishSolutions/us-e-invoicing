"""Normalisation helpers and live FBR lookups used while building payloads."""

import re
from urllib.parse import urlparse

import frappe
import requests
from frappe import _
from frappe.utils import cstr, flt, getdate, nowdate
from frappe.utils.caching import request_cache

from fbr_e_invoicing.utils import FBR_GATEWAY, get_lookup_address, get_lookup_error, get_request_headers

REGISTRATION_URL = f"{FBR_GATEWAY}/dist/v1/Get_Reg_Type"
ACTIVE_TAXPAYER_URL = f"{FBR_GATEWAY}/dist/v1/statl"
HS_UOM_URL = f"{FBR_GATEWAY}/pdi/v2/HS_UOM"
PROVINCES_URL = f"{FBR_GATEWAY}/pdi/v1/provinces"
DOCUMENT_TYPES_URL = f"{FBR_GATEWAY}/pdi/v1/doctypecode"
SALE_TYPES_URL = f"{FBR_GATEWAY}/pdi/v1/transtypecode"
RATES_URL = f"{FBR_GATEWAY}/pdi/v2/SaleTypeToRate"
SRO_SCHEDULES_URL = f"{FBR_GATEWAY}/pdi/v1/SroSchedule"
SRO_ITEMS_URL = f"{FBR_GATEWAY}/pdi/v2/SROItem"
LOOKUP_TIMEOUT = (5, 15)
REGISTRATION_CACHE_SECONDS = 24 * 60 * 60
REFERENCE_CACHE_SECONDS = 7 * 24 * 60 * 60
FAILED_LOOKUP_CACHE_SECONDS = 30 * 60
# After a lookup that got no answer. Otherwise each invoice in the queue would wait for its own.
LOOKUP_PAUSE_SECONDS = 5 * 60

# DI API v1.12, error codes 0401 (seller) and 0002 (buyer)
SELLER_TAX_ID_LENGTHS = {7, 13}
BUYER_TAX_ID_LENGTHS = {7, 9, 13}

PROVINCES = (
    "PUNJAB",
    "SINDH",
    "KHYBER PAKHTUNKHWA",
    "BALOCHISTAN",
    "CAPITAL TERRITORY",
    "GILGIT BALTISTAN",
    "AZAD JAMMU AND KASHMIR",
)

_PROVINCE_ALIASES = {
    # Older versions of this app shipped the misspelled "KYBER PAKHTUNKHWA".
    "KYBER PAKHTUNKHWA": "KHYBER PAKHTUNKHWA",
    "KPK": "KHYBER PAKHTUNKHWA",
    "KP": "KHYBER PAKHTUNKHWA",
    "ISLAMABAD": "CAPITAL TERRITORY",
    "ISLAMABAD CAPITAL TERRITORY": "CAPITAL TERRITORY",
    "ICT": "CAPITAL TERRITORY",
    "AJK": "AZAD JAMMU AND KASHMIR",
    "AZAD KASHMIR": "AZAD JAMMU AND KASHMIR",
}

# ERPNext UOM (lower case) -> FBR UOM description
_UOM_MAP = {
    **dict.fromkeys(
        ("nos", "no", "number", "unit", "units", "each", "ea", "piece", "pieces", "pcs", "pc"),
        "Numbers, pieces, units",
    ),
    **dict.fromkeys(("kg", "kgs", "kilogram", "kilograms"), "KG"),
    **dict.fromkeys(("gram", "grams", "g", "gm"), "Gram"),
    **dict.fromkeys(("litre", "liter", "litres", "liters", "ltr"), "Liter"),
    **dict.fromkeys(("meter", "metre", "meters", "metres", "mtr"), "Meter"),
    **dict.fromkeys(("tonne", "tonnes", "metric ton", "mt"), "MT"),
    **dict.fromkeys(("kwh", "kilowatt-hour", "kilowatt hour"), "KWH"),
    **dict.fromkeys(("square meter", "square metre", "sqm"), "Square Metre"),
    **dict.fromkeys(("square foot", "square feet", "sq ft", "sqft"), "Square Foot"),
    **dict.fromkeys(("cubic meter", "cubic metre", "cbm"), "Cubic Metre"),
    "dozen": "Dozen",
    "pair": "Pair",
    "set": "SET",
    "foot": "Foot",
    "pound": "Pound",
    "carat": "Carat",
    "bag": "Bag",
}


def normalise_province(value):
    """Return the FBR province name, or "" when `value` is not a province."""
    text = re.sub(r"[\s\-_]+", " ", cstr(value)).strip().upper()
    text = _PROVINCE_ALIASES.get(text, text)
    return text if text in PROVINCES else ""


def normalise_tax_id(value):
    """NTN "1234567-8" -> "1234567"; CNIC "35202-1234567-1" -> 13 digits."""
    text = cstr(value).strip().upper()
    match = re.fullmatch(r"([0-9A-Z]\d{6})\s*-\s*\d", text)
    if match:
        return match.group(1)
    return re.sub(r"[^0-9A-Z]", "", text)


def get_tax_id_label(number):
    """What it is called on prints. A person without an NTN is registered with the CNIC."""
    return _("CNIC") if re.fullmatch(r"\d{13}", normalise_tax_id(number)) else _("NTN")


def get_buyer_identity(customer):
    """(number, registration) of a Customer, as long as FBR has not been asked.

    Tax ID and NTN stand for a registered buyer, the CNIC for one who is not.
    """
    ntn = normalise_tax_id(customer.tax_id or customer.ntn)
    registration = customer.custom_fbr_registration_type or ("Registered" if ntn else "Unregistered")
    return ntn or normalise_tax_id(customer.nic), registration


def parse_rate(text):
    """(percent, rupees per unit) of an FBR rate description, or None if unclear.

    FBR's rates are not always a percentage, e.g. "18% along with rupees 60 per
    kilogram" or "Rs.200".
    """
    text = cstr(text).strip().casefold()
    number = r"(\d+(?:\.\d+)?)"
    if match := re.fullmatch(rf"{number}\s*%", text):
        return flt(match.group(1)), 0.0
    if match := re.fullmatch(rf"{number}\s*%\s+along with (?:rupees|rs\.?)\s*{number}\b.*", text):
        return flt(match.group(1)), flt(match.group(2))
    if match := re.fullmatch(rf"(?:rupees|rs\.?)\s*{number}(?:\s*(?:/|per\b).*)?", text):
        return 0.0, flt(match.group(1))
    return None


def map_uom(uom):
    """ERPNext UOM -> FBR UOM: explicit mapping on UOM, then common names, then as is."""
    uom = cstr(uom).strip()
    if not uom:
        return ""
    if frappe.db.has_column("UOM", "custom_fbr_uom"):
        mapped = cstr(frappe.db.get_value("UOM", uom, "custom_fbr_uom")).strip()
        if mapped:
            return mapped
    return _UOM_MAP.get(uom.casefold(), uom)


@request_cache
def get_factor(uom, unit):
    """How many of FBR's `unit`, such as "MT" or "Liter", are in one `uom`. None if ERPNext cannot tell."""
    name = map_uom(uom)
    if name == unit:
        return 1.0
    if (name, unit) == ("KG", "MT"):
        return 0.001
    for row in frappe.get_all(
        "UOM Conversion Factor",
        or_filters={"from_uom": uom, "to_uom": uom},
        fields=["from_uom", "to_uom", "value"],
        order_by="name",
    ):
        is_first = row.from_uom == uom
        if flt(row.value) and map_uom(row.to_uom if is_first else row.from_uom) == unit:
            return flt(row.value) if is_first else 1 / flt(row.value)
    return None


def get_known_uoms():
    """FBR's names of units, in lower case, as far as this site knows them."""
    names = set(_UOM_MAP.values())
    names.update(frappe.get_all("UOM", filters={"custom_fbr_uom": ["is", "set"]}, pluck="custom_fbr_uom"))
    for uoms in frappe.get_all("HS Code", filters={"fbr_uom": ["is", "set"]}, pluck="fbr_uom"):
        names.update(uoms.splitlines())
    return {cstr(name).strip().casefold() for name in names}


def _headers(company):
    return {**get_request_headers(company), "Content-Type": "application/json"}


def _get_pause_key(url, company):
    """For each of the services behind FBR's gateway: the first part of their addresses."""
    return f"fbr_lookup_pause::{urlparse(url).path.split('/')[1]}::{company}"


def _pause_lookups(url, company):
    frappe.cache.set_value(_get_pause_key(url, company), 1, expires_in_sec=LOOKUP_PAUSE_SECONDS)


def _are_lookups_paused(url, company):
    return bool(frappe.cache.get_value(_get_pause_key(url, company)))


def _ask_about_taxpayer(url, request, answer_key, answers, cache_key, company, fresh=False):
    """One cached question about a taxpayer. Returns None when FBR cannot tell.

    `fresh` asks again whatever the cache says, and raises an error if FBR cannot be reached.
    """
    address = get_lookup_address(url, company)
    if not address:
        return None

    cached = None if fresh else frappe.cache.get_value(cache_key)
    if cached is not None:
        return cached or None
    if not fresh and _are_lookups_paused(url, company):
        return None

    result = failure = None
    options = {"json": request, "headers": _headers(company), "timeout": LOOKUP_TIMEOUT}
    try:
        response = requests.post(address, **options)
        if response.status_code == 405:
            # What FBR's documentation says, although it always sends the question as JSON.
            response = requests.get(address, **options)
        data = response.json() if response.status_code == 200 else {}
        if isinstance(data, dict):
            values = {cstr(k).upper(): cstr(v) for k, v in data.items()}
            result = answers.get(values.get(answer_key, "").strip().casefold())
    except ValueError:
        pass
    except requests.exceptions.RequestException as error:
        failure = error
        _pause_lookups(url, company)

    frappe.cache.set_value(
        cache_key,
        result or "",
        expires_in_sec=REGISTRATION_CACHE_SECONDS if result else FAILED_LOOKUP_CACHE_SECONDS,
    )
    if failure and fresh:
        raise failure
    return result


def get_live_registration_type(tax_id, company, fresh=False):
    """Ask FBR whether a buyer is registered. Returns None when it cannot tell."""
    if not tax_id:
        return None
    return _ask_about_taxpayer(
        REGISTRATION_URL,
        {"Registration_No": tax_id},
        "REGISTRATION_TYPE",
        {"registered": "Registered", "unregistered": "Unregistered"},
        f"fbr_registration_type::{tax_id}",
        company,
        fresh,
    )


def get_active_taxpayer_status(tax_id, company, date=None, fresh=False):
    """ "Active" or "Inactive" on FBR's Active Taxpayers List, None when it cannot tell."""
    if not tax_id:
        return None
    date = cstr(getdate(date or nowdate()))
    return _ask_about_taxpayer(
        ACTIVE_TAXPAYER_URL,
        {"regno": tax_id, "date": date},
        "STATUS",
        {"active": "Active", "in-active": "Inactive", "inactive": "Inactive"},
        f"fbr_active_taxpayer::{tax_id}::{date}",
        company,
        fresh,
    )


def get_hs_code_uoms(hs_code, company, allow_remote=False):
    """UOMs FBR accepts for an HS Code. Stored on HS Code once fetched."""
    if not hs_code or not frappe.db.has_column("HS Code", "fbr_uom"):
        return []

    stored = cstr(frappe.db.get_value("HS Code", hs_code, "fbr_uom"))
    uoms = [line.strip() for line in stored.splitlines() if line.strip()]
    if uoms or not allow_remote:
        return uoms

    address = get_lookup_address(HS_UOM_URL, company)
    cache_key = f"fbr_hs_uom_failed::{hs_code}"
    if not address or frappe.cache.get_value(cache_key) or _are_lookups_paused(HS_UOM_URL, company):
        return []

    try:
        response = requests.get(
            address,
            params={"hs_code": hs_code, "annexure_id": 3},
            headers=_headers(company),
            timeout=LOOKUP_TIMEOUT,
        )
        data = response.json() if response.status_code == 200 else []
        if isinstance(data, list):
            uoms = [
                cstr(row.get("description")).strip()
                for row in data
                if isinstance(row, dict) and cstr(row.get("description")).strip()
            ]
    except ValueError:
        # An answer, but none that can be read.
        uoms = []
    except requests.exceptions.RequestException:
        uoms = []
        _pause_lookups(HS_UOM_URL, company)

    if uoms:
        frappe.db.set_value("HS Code", hs_code, "fbr_uom", "\n".join(uoms), update_modified=False)
    else:
        frappe.cache.set_value(cache_key, 1, expires_in_sec=FAILED_LOOKUP_CACHE_SECONDS)
    return uoms


# ============================================================
# REFERENCE LISTS: SALE TYPES, RATES, SRO SCHEDULES
# ============================================================


def _get_reference_list(company, url, id_key, label_key, params=None, allow_remote=True):
    """[{"id", "label"}] from an FBR reference API, cached for a week."""
    cache_key = f"fbr_reference::{url}::{frappe.as_json(params or {}, indent=None)}"
    cached = frappe.cache.get_value(cache_key)
    if cached is not None or not allow_remote or _are_lookups_paused(url, company):
        return cached or []

    address = get_lookup_address(url, company)
    if not address:
        return []
    rows = []
    try:
        response = requests.get(address, params=params, headers=_headers(company), timeout=LOOKUP_TIMEOUT)
        data = response.json() if response.status_code == 200 else []
        for row in data if isinstance(data, list) else []:
            # FBR's key casing is erratic: "transactioN_TYPE_ID", "ratE_DESC".
            values = {cstr(k).upper(): v for k, v in row.items()} if isinstance(row, dict) else {}
            if cstr(values.get(label_key)).strip():
                rows.append({"id": values.get(id_key), "label": cstr(values[label_key]).strip()})
    except ValueError:
        # An answer, but none that can be read.
        rows = []
    except requests.exceptions.RequestException:
        rows = []
        _pause_lookups(url, company)

    frappe.cache.set_value(
        cache_key,
        rows,
        expires_in_sec=REFERENCE_CACHE_SECONDS if rows else FAILED_LOOKUP_CACHE_SECONDS,
    )
    return rows


def get_sale_type_key(text):
    """The same for all ways to write a sale type. FBR spells SRO.297(I)/2023 with a pipe character."""
    return re.sub(r"[^a-z0-9]", "", cstr(text).casefold().replace("|", "i"))


def _find_live_sale_type(sale_type, company, allow_remote):
    key = get_sale_type_key(sale_type)
    rows = _get_reference_list(
        company,
        SALE_TYPES_URL,
        "TRANSACTION_TYPE_ID",
        "TRANSACTION_DESC",
        allow_remote=allow_remote,
    )
    return next((row for row in rows if get_sale_type_key(row["label"]) == key), None)


def get_fbr_sale_type_name(sale_type, company, allow_remote=False):
    """The sale type spelled the way FBR's own list spells it, if that is known."""
    row = _find_live_sale_type(sale_type, company, allow_remote) if sale_type else None
    return row["label"] if row else sale_type


def _get_province_code(company):
    province = normalise_province(frappe.get_cached_value("Company", company, "custom_province"))
    rows = _get_reference_list(company, PROVINCES_URL, "STATEPROVINCECODE", "STATEPROVINCEDESC")
    code = next((row["id"] for row in rows if normalise_province(row["label"]) == province), None)
    if not (province and code):
        frappe.throw(_("Could not match the Province of Company {0} with FBR's list.").format(company))
    return code


def _check_reference_access(company):
    frappe.has_permission("Item", "read", throw=True)
    frappe.has_permission("Company", "read", doc=company, throw=True)
    if error := get_lookup_error(company):
        frappe.throw(error)


@frappe.whitelist()
def get_document_types(company: str):
    """Document types FBR's API accepts today, to see when it adds one.

    v1.12 lists only Sale Invoice and Debit Note.
    """
    _check_reference_access(company)
    return get_live_document_types(company)


def get_live_document_types(company):
    return _get_reference_list(company, DOCUMENT_TYPES_URL, "DOCTYPEID", "DOCDESCRIPTION")


@frappe.whitelist()
def get_rates(company: str, sale_type: str):
    """Rates FBR accepts today for a sale type."""
    from fbr_e_invoicing.api.build_fbr_payload import get_scenario_id, map_sale_type_for_payload

    _check_reference_access(company)
    fbr_name = map_sale_type_for_payload(sale_type, get_scenario_id(sale_type))
    row = _find_live_sale_type(fbr_name, company, allow_remote=True)
    if not row:
        frappe.throw(_("FBR's list of sale types has no {0}, or is unavailable.").format(fbr_name))
    return _get_reference_list(
        company,
        RATES_URL,
        "RATE_ID",
        "RATE_DESC",
        {
            "date": getdate().strftime("%d-%b-%Y"),
            "transTypeId": row["id"],
            "originationSupplier": _get_province_code(company),
        },
    )


@frappe.whitelist()
def get_sro_schedules(company: str, rate_id: str | int):
    """SROs and schedules FBR lists for a rate."""
    _check_reference_access(company)
    return _get_reference_list(
        company,
        SRO_SCHEDULES_URL,
        "SRO_ID",
        "SRO_DESC",
        {
            "rate_id": rate_id,
            "date": getdate().strftime("%d-%b-%Y"),
            "origination_supplier_csv": _get_province_code(company),
        },
    )


@frappe.whitelist()
def get_sro_items(company: str, sro_id: str | int):
    """Serial numbers FBR lists for an SRO or schedule."""
    _check_reference_access(company)
    return _get_reference_list(
        company,
        SRO_ITEMS_URL,
        "SRO_ITEM_ID",
        "SRO_ITEM_DESC",
        {"date": cstr(getdate()), "sro_id": sro_id},
    )
