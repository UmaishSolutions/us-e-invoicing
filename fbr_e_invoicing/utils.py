"""FBR settings of a Company and of the site."""

from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import cint, cstr
from frappe.utils.password import get_decrypted_password

SETTINGS = "FBR E-Invoicing Setup"

INTEGRATOR = "FBR Integrator"

FBR_GATEWAY = "https://gw.fbr.gov.pk"
FBR_PRODUCTION_ENDPOINT = f"{FBR_GATEWAY}/di_data/v1/di/postinvoicedata"
FBR_SANDBOX_ENDPOINT = f"{FBR_PRODUCTION_ENDPOINT}_sb"
FBR_ENDPOINTS = {
    "sandbox testing": FBR_SANDBOX_ENDPOINT,
    "production": FBR_PRODUCTION_ENDPOINT,
}
# Where FBR checks an invoice without recording it.
FBR_CHECK_ENDPOINTS = {
    mode: url.replace("postinvoicedata", "validateinvoicedata") for mode, url in FBR_ENDPOINTS.items()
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
    """Reports real invoices. Nothing that happens in the sandbox, or on a copy, concerns FBR."""
    return is_fbr_enabled(company) and is_production(company) and not is_copy()


def is_copy():
    """Whether this database was made on another site. A backup that is restored for a test has the
    invoices, the token and the queue of the real one."""
    live_site = cstr(get_setting("live_site"))
    return bool(live_site) and live_site != frappe.local.site


def get_integrator(company=None):
    """The licensed integrator that passes on the invoices of the Company. None if that is PRAL itself: its
    gateway is FBR's own."""
    name = get_company_field(company, "custom_fbr_integrator")
    return frappe.get_cached_doc(INTEGRATOR, name) if name else None


def get_token(company=None):
    """The token of the Company for its current Mode, from PRAL or the integrator. Stored encrypted.

    Without one, `PRAL_AUTHORIZATION_TOKEN` in the site's configuration is used.
    """
    name = resolve_company(company)
    fieldname = FBR_TOKEN_FIELDS.get(get_mode(company).casefold())
    token = None
    if name and fieldname:
        token = get_decrypted_password("Company", name, fieldname, raise_exception=False)
    return cstr(token or frappe.conf.get("PRAL_AUTHORIZATION_TOKEN")).strip()


def get_endpoint(company=None, check_only=False):
    """Where the invoices of the Company go in its Mode. With `check_only` the address that records
    nothing. "" if there is none."""
    mode = get_mode(company).casefold()
    if mode not in FBR_ENDPOINTS:
        return ""
    if integrator := get_integrator(company):
        return integrator.get_address(is_production(company), check_only)
    return (FBR_CHECK_ENDPOINTS if check_only else FBR_ENDPOINTS)[mode]


def get_request_headers(company):
    """What shows FBR or the integrator who asks."""
    token = get_token(company)
    integrator = get_integrator(company)
    return integrator.get_headers(token) if integrator else {"Authorization": f"Bearer {token}"}


def get_lookup_address(url, company):
    """Where a question goes that FBR's gateway answers at `url`. "" if this Company cannot ask it: it has
    no token, or an integrator that does not pass on questions."""
    if not get_token(company):
        return ""
    integrator = get_integrator(company)
    if not integrator:
        return url
    return url.replace(FBR_GATEWAY, integrator.lookup_url) if integrator.lookup_url else ""


def can_look_up(company):
    """Whether FBR answers questions of this Company, about HS Codes or taxpayers for example."""
    return bool(get_lookup_address(FBR_GATEWAY, company))


def get_lookup_error(company):
    """Why not, or ''."""
    if can_look_up(company):
        return ""
    if get_token(company):
        return _("{0} does not pass on questions to FBR: it has no Address for Lookups.").format(
            get_integrator(company).name
        )
    return _("On the FBR tab of Company {0}, enter the {1} token.").format(company, _(get_mode(company)))


def get_configuration_error(company):
    """Why invoices of this Company cannot be sent, or ''."""
    if not frappe.db.has_column("Company", "custom_fbr_integrator"):
        # New code and the old database, as during an update: it is not known yet where the invoices go.
        return _("The app was updated, but this site was not: run bench migrate. Invoices wait until then.")
    mode = get_mode(company)
    if mode.casefold() not in FBR_ENDPOINTS:
        return _("On the FBR tab of Company {0}, choose the Mode.").format(company)
    if not get_endpoint(company):
        return _("{0} {1} has no address for {2}.").format(
            _(INTEGRATOR), get_integrator(company).name, _(mode)
        )
    if not get_token(company):
        return _("On the FBR tab of Company {0}, enter the {1} token.").format(company, _(mode))
    return get_copy_message() if is_production(company) and is_copy() else ""


def get_copy_message():
    return _(
        "This is a copy of the site {0}, so nothing is reported to FBR. For tests, choose Sandbox Testing as "
        "the Mode of the Company. If this site replaces the other one, confirm it on {1}."
    ).format(get_setting("live_site"), _(SETTINGS))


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


def read_data(name):
    """What a file in the folder `data` of the app says"""
    return frappe.get_file_json(frappe.get_app_path("fbr_e_invoicing", "data", f"{name}.json"))


def get_children(doctype, fieldname, names, fields):
    """{document: rows} of a child table, with those of the fields that this version of ERPNext has."""
    children = defaultdict(list)
    table = frappe.get_meta(doctype).get_field(fieldname)
    if not (table and names):
        return children
    meta = frappe.get_meta(table.options)
    for row in frappe.get_all(
        table.options,
        filters={"parent": ["in", names], "parenttype": doctype, "parentfield": fieldname},
        fields=["name", "parent", *(field for field in fields if meta.has_field(field))],
        order_by="parent asc, idx asc",
    ):
        children[row.parent].append(row)
    return children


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
    if fieldtype in ("Data", "Link", "Dynamic Link"):
        # Otherwise a column whose first cell is empty or looks like a number goes to the right.
        column["align"] = "left"
    return column
