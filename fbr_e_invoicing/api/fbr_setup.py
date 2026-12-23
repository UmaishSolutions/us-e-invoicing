"""What a Company still needs before FBR accepts its invoices."""

import frappe
from frappe import _
from frappe.utils import cint, cstr, nowdate

from fbr_e_invoicing.master_data import SALE_TYPES
from fbr_e_invoicing.utils import (
    SETTINGS,
    get_company_field,
    get_enabled_companies,
    get_mode,
    get_token,
    is_fbr_enabled,
    is_production,
    resolve_company,
)

PRODUCTION = "Production"
INVOICE_FORMAT = "FBR Sales Invoice"


def follow_mode(doc, method=None):
    """`validate` of Company: what changes when it goes live, and when it goes back to testing."""
    if not cint(doc.get("custom_fbr_enabled")):
        return
    if doc.get("custom_fbr_mode") == PRODUCTION and not doc.get("custom_fbr_reporting_since"):
        doc.custom_fbr_reporting_since = nowdate()
    if doc.is_new() or not doc.has_value_changed("custom_fbr_mode"):
        return
    if doc.custom_fbr_mode == PRODUCTION:
        frappe.msgprint(
            _("From now on the invoices of {0} are reported to FBR for real.").format(doc.name),
            title=_("FBR"),
            indicator="green",
        )
    else:
        frappe.msgprint(
            _(
                "From now on the invoices of {0} only go to FBR's test system. What it accepts are "
                "not tax invoices."
            ).format(doc.name),
            title=_("FBR"),
            indicator="orange",
        )


def get_setup_steps(company):
    """[{title, help, done, route}] in the order in which they are best done."""
    from fbr_e_invoicing.api.build_fbr_payload import get_address_text
    from fbr_e_invoicing.api.fbr_letterhead import get_missing_details
    from fbr_e_invoicing.api.fbr_reference import normalise_tax_id

    doc = frappe.get_cached_doc("Company", company)
    form = ["Form", "Company", company]
    mode = get_mode(company)
    items = count_items_without_data()
    format_to_change = get_print_without_qr_code(company)
    missing = get_missing_details(doc)
    choose_formats = _(
        "What you print has to show FBR's logo and QR code. Open {0} and click Set as Default. "
        "In each POS Profile, choose {1} or {2}."
    ).format(INVOICE_FORMAT, "FBR Receipt", "FBR POS Invoice")
    steps = [
        (
            _("Tax ID"),
            _("The NTN or CNIC the Company is registered with."),
            bool(normalise_tax_id(doc.tax_id)),
            form,
        ),
        (_("Province"), _("The province the Company sells from."), bool(doc.get("custom_province")), form),
        (
            _("Address"),
            _("FBR wants the address of the seller on every invoice."),
            bool(get_address_text("Company", company)),
            form,
        ),
        (
            _("Enable FBR Digital Invoicing"),
            _("On the FBR tab of the Company. Start with the Mode Sandbox Testing."),
            is_fbr_enabled(company) and bool(mode),
            form,
        ),
        (
            _("{0} Token").format(_(mode) if mode else ""),
            _("PRAL gives it out in IRIS under Digital Invoicing."),
            bool(get_token(company)),
            form,
        ),
        (
            _("HS Codes and Units"),
            _("Fetch FBR's lists on FBR E-Invoicing Setup."),
            bool(frappe.db.get_value("HS Code", {})),
            ["Form", SETTINGS],
        ),
        (
            _("Items"),
            _("Items for sale without an HS Code or Sale Type: {0}. FBR Data Check lists them.").format(items)
            if items
            else _("All items for sale have an HS Code and a Sale Type."),
            not items,
            ["query-report", "FBR Data Check", {"check_for": "Items"}],
        ),
        (
            _("Print Formats"),
            choose_formats,
            not format_to_change,
            ["Form", *(format_to_change or ("Print Format", INVOICE_FORMAT))],
        ),
        (
            _("Header of Prints"),
            _("The top of every FBR print shows who it is from. Still missing on the Company: {0}.").format(
                ", ".join(missing)
            )
            if missing
            else _("The top of every FBR print shows the logo, address, phone, NTN and STRN."),
            not missing,
            form,
        ),
        (
            _("Test Invoice"),
            _("Submit an invoice and post it to FBR's test system."),
            is_production(company)
            or bool(frappe.db.exists("FBR Logs", {"company": company, "status": "Success"})),
            ["List", "Sales Invoice"],
        ),
        (
            _("Go Live"),
            _("Enter the token for Production and change the Mode."),
            is_fbr_enabled(company) and is_production(company),
            form,
        ),
    ]
    return [
        {"title": cstr(title).strip(), "help": text, "done": bool(done), "route": route}
        for title, text, done, route in steps
    ]


def count_items_without_data():
    return frappe.get_all(
        "Item",
        filters={"disabled": 0, "is_sales_item": 1, "has_variants": 0},
        or_filters={"custom_hs_code": ["is", "not set"], "custom_sale_type": ["is", "not set"]},
        fields=[{"COUNT": "name", "as": "items"}],
        order_by=None,
    )[0]["items"]


def get_print_without_qr_code(company):
    """(DocType, name) of what to change first, or None if every invoice is printed with it."""
    if not _shows_qr_code(frappe.get_meta("Sales Invoice").default_print_format):
        return "Print Format", INVOICE_FORMAT
    for profile in frappe.get_all(
        "POS Profile",
        filters={"company": company, "disabled": 0},
        fields=["name", "print_format"],
        order_by="name",
    ):
        if not _shows_qr_code(profile.print_format or frappe.get_meta("POS Invoice").default_print_format):
            return "POS Profile", profile.name
    return None


def _shows_qr_code(print_format):
    """It is one of this app, or somebody has built the FBR Invoice Number into it."""
    content = print_format and frappe.db.get_value("Print Format", print_format, ["html", "format_data"])
    return any("fbr_" in cstr(text) for text in content or ())


def get_scenarios(company):
    """FBR's test cases, and which ones its test system has accepted from this Company.

    PRAL asks for some of them before it hands out the token for Production. Which ones
    depends on the business, and is shown in IRIS.
    """
    accepted = set(
        frappe.get_all(
            "FBR Logs",
            filters={"company": company, "sandbox": 1, "status": "Success", "scenario_id": ["is", "set"]},
            distinct=True,
            pluck="scenario_id",
            order_by="scenario_id",
        )
    )
    return [
        {"scenario": scenario, "sale_type": sale_type, "accepted": scenario in accepted}
        for sale_type, scenario in sorted(SALE_TYPES.items(), key=lambda row: row[1])
    ]


@frappe.whitelist()
def get_setup_guide():
    """The steps for the workspace. Empty once a Company reports to FBR."""
    if not frappe.has_permission("Company", "write"):
        return {}
    company = resolve_company()
    companies = get_enabled_companies()
    if company not in companies and companies:
        company = companies[0]
    if not company or any(is_production(name) for name in companies):
        return {}
    frappe.has_permission("Company", "read", doc=company, throw=True)
    return {"company": company, "steps": get_setup_steps(company)}


def get_reporting_start(company):
    """The day from which FBR should have every invoice."""
    start = get_company_field(company, "custom_fbr_reporting_since") if is_production(company) else None
    return start or _get_first_reported_date(company) or nowdate()


def _get_first_reported_date(company):
    from fbr_e_invoicing.api.fbr_status import SUPPORTED_DOCTYPES, get_sandbox_flag

    dates = [
        frappe.db.get_value(
            doctype,
            {
                "company": company,
                "docstatus": 1,
                "custom_fbr_invoice_number": ["is", "set"],
                "custom_fbr_sandbox": get_sandbox_flag(company),
            },
            "posting_date",
            order_by="posting_date asc",
        )
        for doctype in SUPPORTED_DOCTYPES
    ]
    return min((date for date in dates if date), default=None)
