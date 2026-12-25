"""Settings of a Company: from where old versions kept them, and values for the new fields."""

import frappe
from frappe.utils import cstr
from frappe.utils.password import get_decrypted_password, set_encrypted_password

from fbr_e_invoicing.api.fbr_signature import (
    CERTIFICATE_FIELD,
    PASSWORD_FIELD,
    load_certificate,
    set_certificate_details,
)
from fbr_e_invoicing.api.fbr_validation import BY_PROVINCE
from fbr_e_invoicing.utils import FBR_TOKEN_FIELDS, SETTINGS, get_mode

# Before version 1.6 tokens were plain text, and there was one configuration for the whole site.
PLAIN_TOKEN_FIELD = "custom_fbr_authorization_token"
SITE_SETTINGS = {
    "mode": "custom_fbr_mode",
    # An address then. `v1_18.create_integrators` makes a record of it.
    "api_endpoint": "custom_fbr_integrator",
    "enabled": "custom_fbr_enabled",
}
OBSOLETE_SETTINGS = (
    *SITE_SETTINGS,
    "hs_codes_retrieved",
    "is_api_token_valid",
    "master_data_retrieved",
    "pral_authorization_token",
    "pral_login_id",
    "pral_login_password",
)


def execute():
    move_site_settings()
    encrypt_plain_tokens()
    set_new_settings()
    fill_new_company_fields()
    frappe.db.delete("Singles", {"doctype": SETTINGS, "field": ["in", OBSOLETE_SETTINGS]})
    frappe.clear_cache(doctype=SETTINGS)
    frappe.clear_cache(doctype="Company")


def _get_old_setting(fieldname):
    """Straight from the database: the settings no longer have these fields."""
    singles = frappe.qb.DocType("Singles")
    rows = (
        frappe.qb.from_(singles)
        .select(singles.value)
        .where((singles.doctype == SETTINGS) & (singles.field == fieldname))
        .run()
    )
    return cstr(rows[0][0]).strip() if rows else ""


def move_site_settings():
    company = frappe.defaults.get_global_default("company")
    if not company or not frappe.db.exists("Company", company):
        return
    # The Mode comes first: it decides where the token belongs.
    for fieldname, company_field in SITE_SETTINGS.items():
        value = _get_old_setting(fieldname)
        if value and cstr(frappe.db.get_value("Company", company, company_field)) in ("", "0"):
            frappe.db.set_value("Company", company, company_field, value, update_modified=False)
    _set_token(company, _get_old_setting("pral_authorization_token"))


def _set_token(company, token):
    fieldname = FBR_TOKEN_FIELDS.get(get_mode(company).casefold(), "custom_fbr_sandbox_token")
    if token and not get_decrypted_password("Company", company, fieldname, raise_exception=False):
        set_encrypted_password("Company", company, token, fieldname)
        frappe.db.set_value("Company", company, fieldname, "*" * len(token), update_modified=False)


def encrypt_plain_tokens():
    if not frappe.db.has_column("Company", PLAIN_TOKEN_FIELD):
        return
    companies = frappe.qb.DocType("Company")
    token = companies[PLAIN_TOKEN_FIELD]
    for name, value in frappe.qb.from_(companies).select(companies.name, token).where(token != "").run():
        _set_token(name, cstr(value).strip())
    frappe.qb.update(companies).set(token, None).run()
    frappe.delete_doc_if_exists("Custom Field", f"Company-{PLAIN_TOKEN_FIELD}", force=True)


def set_new_settings():
    """Fields of a single doctype do not get their default on sites that already have it."""
    for field in frappe.get_meta(SETTINGS).fields:
        if field.default and not _get_old_setting(field.fieldname):
            frappe.db.set_single_value(SETTINGS, field.fieldname, field.default)
    if frappe.db.get_value("HS Code", {}):
        frappe.db.set_single_value(SETTINGS, "master_data_status", "Up to Date")


def fill_new_company_fields():
    for company in frappe.get_all(
        "Company", fields=["name", "country", "custom_fbr_enabled", CERTIFICATE_FIELD]
    ):
        values = {}
        if company.country == "Pakistan" or company.custom_fbr_enabled:
            # This is how the app has worked until now.
            values["custom_fbr_sales_taxes"] = BY_PROVINCE
        if company[CERTIFICATE_FIELD]:
            values.update(_get_certificate_details(company.name, company[CERTIFICATE_FIELD]))
        if values:
            frappe.db.set_value("Company", company.name, values, update_modified=False)


def _get_certificate_details(company, file_url):
    details = frappe._dict()
    try:
        password = get_decrypted_password("Company", company, PASSWORD_FIELD, raise_exception=False)
        set_certificate_details(details, load_certificate(file_url, password)[1])
    except Exception:
        # Signing reports it as well. The Company form then asks for a new certificate.
        frappe.clear_last_message()
        frappe.log_error(title=f"FBR: certificate of {company} not read", message=frappe.get_traceback())
    return details
