"""FBR settings of a Company and of the site."""

import frappe
from frappe import _
from frappe.utils import cint, cstr
from frappe.utils.password import get_decrypted_password

SETTINGS = "FBR E-Invoicing Setup"

FBR_PRODUCTION_ENDPOINT = "https://gw.fbr.gov.pk/di_data/v1/di/postinvoicedata"
FBR_SANDBOX_ENDPOINT = f"{FBR_PRODUCTION_ENDPOINT}_sb"
FBR_ENDPOINTS = {
    "sandbox testing": FBR_SANDBOX_ENDPOINT,
    "production": FBR_PRODUCTION_ENDPOINT,
}
FBR_TOKEN_FIELDS = {
    "sandbox testing": "custom_fbr_sandbox_token",
    "production": "custom_fbr_production_token",
}

DEFAULT_MAX_ATTEMPTS = 10
DEFAULT_FIRST_WAIT_MINUTES = 15


# ============================================================
# COMPANY
# ============================================================


def resolve_company(company=None):
    """The Company to read settings from: the given one, else the Default Company."""
    return company or frappe.defaults.get_global_default("company")


def get_company_field(company, fieldname):
    """A custom FBR field of the Company. None if the app is not fully installed yet."""
    company = resolve_company(company)
    if not company or not frappe.db.has_column("Company", fieldname):
        return None
    return frappe.db.get_value("Company", company, fieldname)


def is_fbr_enabled(company=None):
    """The switch for everything this app does for a Company."""
    return bool(cint(get_company_field(company, "custom_fbr_enabled")))


def get_mode(company=None):
    """Sandbox Testing or Production."""
    return cstr(get_company_field(company, "custom_fbr_mode")).strip()


def is_production(company=None):
    return get_mode(company).casefold() == "production"


def is_live(company):
    """Reports real invoices. Nothing that happens in the sandbox concerns FBR."""
    return is_fbr_enabled(company) and is_production(company)


def get_token(company=None):
    """The PRAL token of the Company for its current Mode, stored encrypted.

    Without one, `PRAL_AUTHORIZATION_TOKEN` in the site's configuration is used.
    """
    name = resolve_company(company)
    fieldname = FBR_TOKEN_FIELDS.get(get_mode(company).casefold())
    token = None
    if name and fieldname:
        token = get_decrypted_password("Company", name, fieldname, raise_exception=False)
    return cstr(token or frappe.conf.get("PRAL_AUTHORIZATION_TOKEN")).strip()


def get_endpoint(company=None):
    """The API endpoint entered on the Company, else FBR's own one for its Mode."""
    endpoint = cstr(get_company_field(company, "custom_fbr_api_endpoint")).strip()
    return endpoint or FBR_ENDPOINTS.get(get_mode(company).casefold(), "")


def get_endpoint_mode_error(company=None):
    """Message when a sandbox Company points at the live FBR endpoint or vice versa."""
    endpoint = get_endpoint(company).rstrip("/")
    expected = FBR_ENDPOINTS.get(get_mode(company).casefold())
    if expected and endpoint in FBR_ENDPOINTS.values() and endpoint != expected:
        return _(
            "FBR API Endpoint on Company {0} does not match its Mode. "
            "Clear it to use the right one automatically."
        ).format(resolve_company(company))
    return ""


def get_configuration_error(company):
    """Why invoices of this Company cannot be sent, or ''."""
    if not get_endpoint(company):
        return _("On the FBR tab of Company {0}, choose the Mode.").format(company)
    if not get_token(company):
        return _("On the FBR tab of Company {0}, enter the {1} token.").format(company, _(get_mode(company)))
    return get_endpoint_mode_error(company)


def get_enabled_companies():
    if not frappe.db.has_column("Company", "custom_fbr_enabled"):
        return []
    return frappe.get_all("Company", filters={"custom_fbr_enabled": 1}, order_by="name", pluck="name")


# ============================================================
# SITE
# ============================================================


def get_setting(fieldname):
    return frappe.db.get_single_value(SETTINGS, fieldname)


def get_max_attempts():
    return cint(get_setting("max_attempts")) or DEFAULT_MAX_ATTEMPTS


def get_first_wait_minutes():
    return cint(get_setting("first_wait_minutes")) or DEFAULT_FIRST_WAIT_MINUTES


def describe_user(user=None):
    """Name and email address, for records that are read years later.

    From version 17 on the name of a User is random.
    """
    user = user or frappe.session.user
    full_name, email = frappe.db.get_value("User", user, ["full_name", "email"]) or (None, None)
    return f"{full_name} ({email})" if full_name and email else full_name or email or user


def get_report_column(label, fieldname, width, fieldtype="Data", options=None, **values):
    """A column of a query report."""
    column = {
        "label": label,
        "fieldname": fieldname,
        "fieldtype": fieldtype,
        "options": options,
        "width": width,
        **values,
    }
    if fieldtype == "Data":
        # Otherwise a column whose first cell is empty or looks like a number goes to the right.
        column["align"] = "left"
    return column
