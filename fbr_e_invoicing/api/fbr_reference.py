"""Normalisation helpers and live FBR lookups used while building payloads."""

import re

import frappe
import requests
from frappe.utils import cstr

FBR_BASE_URL = "https://gw.fbr.gov.pk"
REGISTRATION_URL = f"{FBR_BASE_URL}/dist/v1/Get_Reg_Type"
HS_UOM_URL = f"{FBR_BASE_URL}/pdi/v2/HS_UOM"
LOOKUP_TIMEOUT = (5, 15)
REGISTRATION_CACHE_SECONDS = 24 * 60 * 60
FAILED_LOOKUP_CACHE_SECONDS = 30 * 60

VALID_TAX_ID_LENGTHS = {7, 9, 13}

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


def is_valid_tax_id(value):
    return len(cstr(value)) in VALID_TAX_ID_LENGTHS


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


def _headers(token):
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def _get_token(company):
    from fbr_e_invoicing.utils import _get_pral_token

    return _get_pral_token(company)


def get_live_registration_type(tax_id, company):
    """Ask FBR whether a buyer is registered. Returns None when it cannot tell."""
    token = _get_token(company)
    if not (tax_id and token):
        return None

    cache_key = f"fbr_registration_type::{tax_id}"
    cached = frappe.cache.get_value(cache_key)
    if cached is not None:
        return cached or None

    result = None
    try:
        response = requests.post(
            REGISTRATION_URL,
            json={"Registration_No": tax_id},
            headers=_headers(token),
            timeout=LOOKUP_TIMEOUT,
        )
        data = response.json() if response.status_code == 200 else {}
        if isinstance(data, dict):
            values = {cstr(k).upper(): cstr(v) for k, v in data.items()}
            text = values.get("REGISTRATION_TYPE", "").strip().casefold()
            result = {"registered": "Registered", "unregistered": "Unregistered"}.get(text)
    except (requests.exceptions.RequestException, ValueError):
        result = None

    frappe.cache.set_value(
        cache_key,
        result or "",
        expires_in_sec=REGISTRATION_CACHE_SECONDS if result else FAILED_LOOKUP_CACHE_SECONDS,
    )
    return result


def get_hs_code_uoms(hs_code, company, allow_remote=False):
    """UOMs FBR accepts for an HS Code. Stored on HS Code once fetched."""
    if not hs_code or not frappe.db.has_column("HS Code", "fbr_uom"):
        return []

    stored = cstr(frappe.db.get_value("HS Code", hs_code, "fbr_uom"))
    uoms = [line.strip() for line in stored.splitlines() if line.strip()]
    if uoms or not allow_remote:
        return uoms

    token = _get_token(company)
    cache_key = f"fbr_hs_uom_failed::{hs_code}"
    if not token or frappe.cache.get_value(cache_key):
        return []

    try:
        response = requests.get(
            HS_UOM_URL,
            params={"hs_code": hs_code, "annexure_id": 3},
            headers=_headers(token),
            timeout=LOOKUP_TIMEOUT,
        )
        data = response.json() if response.status_code == 200 else []
        if isinstance(data, list):
            uoms = [
                cstr(row.get("description")).strip()
                for row in data
                if isinstance(row, dict) and cstr(row.get("description")).strip()
            ]
    except (requests.exceptions.RequestException, ValueError):
        uoms = []

    if uoms:
        frappe.db.set_value(
            "HS Code", hs_code, "fbr_uom", "\n".join(uoms), update_modified=False
        )
    else:
        frappe.cache.set_value(cache_key, 1, expires_in_sec=FAILED_LOOKUP_CACHE_SECONDS)
    return uoms
