"""What a Company still needs before FBR accepts its invoices."""

import frappe
from frappe import _
from frappe.utils import cint, cstr, nowdate

from fbr_e_invoicing.api.fbr_print_formats import (
    get_default_format,
    get_tills_without_qr_code,
    shows_qr_code,
)
from fbr_e_invoicing.master_data import SALE_TYPES
from fbr_e_invoicing.utils import (
    SETTINGS,
    get_company_field,
    get_enabled_companies,
    get_integrator,
    get_mode,
    get_setting,
    get_token,
    is_fbr_enabled,
    is_production,
    resolve_company,
)

PRODUCTION = "Production"


def follow_mode(doc, method=None):
    """`validate` of Company: what changes when it goes live, and when it goes back to testing."""
    if not cint(doc.get("custom_fbr_enabled")):
        return
    _check_report_addresses(doc)
    if doc.get("custom_fbr_mode") == PRODUCTION and not doc.get("custom_fbr_reporting_since"):
        doc.custom_fbr_reporting_since = nowdate()
    if doc.is_new() or not doc.has_value_changed("custom_fbr_mode"):
        return
    is_live = doc.custom_fbr_mode == PRODUCTION
    if is_live:
        remember_site()
        message = _("From now on the invoices of {0} are reported to FBR for real.").format(doc.name)
    else:
        message = _(
            "From now on the invoices of {0} only go to FBR's test system. What it accepts are "
            "not tax invoices."
        ).format(doc.name)
    if waiting := _empty_queue(doc.name, status=["!=", "Processing"] if is_live else "Pending"):
        message += "<br><br>" + _(
            "{0} invoices were still waiting to be sent. They were taken out of the queue: they were "
            "meant for the other system. The FBR Dashboard shows those that FBR should have."
        ).format(waiting)
    if is_live and not _has_token(doc):
        message += "<br><br>" + _(
            "The Production Token is still missing. Until it is entered, sales wait in the FBR Queue."
        )
    frappe.msgprint(message, title=_("FBR"), indicator="green" if is_live else "orange")


def _has_token(doc):
    token = doc.get_password("custom_fbr_production_token", raise_exception=False)
    return bool(token or frappe.conf.get("PRAL_AUTHORIZATION_TOKEN"))


def _check_report_addresses(doc):
    """A report that nobody gets would have to be noticed within 24 hours."""
    if (
        doc.get("custom_fbr_failure_reports") == "Automatic"
        and doc.has_value_changed("custom_fbr_failure_reports")
        and not (doc.get("custom_fbr_board_email") or doc.get("custom_fbr_commissioner_email"))
    ):
        frappe.throw(
            _("For automatic Failure Reports, enter the email address of FBR or of the Commissioner.")
        )


def remember_site():
    """Where invoices are reported from. A copy of the database on another site must not do it as well."""
    if not get_setting("live_site"):
        frappe.db.set_single_value(SETTINGS, "live_site", frappe.local.site)


@frappe.whitelist(methods=["POST"])
def note_restored_database():
    """This database was restored from a backup, and from now on this site reports the invoices.

    What was waiting when the backup was made may have reached FBR since. So a person has to look it up.
    """
    from fbr_e_invoicing.api.fbr_client import UNCONFIRMED
    from fbr_e_invoicing.api.fbr_queue import FAILED

    frappe.only_for("System Manager")
    frappe.db.set_single_value(SETTINGS, "live_site", frappe.local.site)
    companies = [name for name in get_enabled_companies() if is_production(name)]
    names = frappe.get_all(
        "FBR Queue",
        filters={"company": ["in", companies], "failure_type": ["!=", UNCONFIRMED]},
        pluck="name",
    )
    for name in names:
        frappe.db.set_value(
            "FBR Queue",
            name,
            {
                "status": FAILED,
                "failure_type": UNCONFIRMED,
                "next_retry_at": None,
                "error_message": _(
                    "The database was restored from a backup. FBR may have this invoice since: look it up "
                    "in IRIS."
                ),
            },
        )
    return len(names)


def _empty_queue(company, status):
    """An invoice is sent to the system that is chosen by then. A test must not become a sale. What FBR may
    have for real stays, until somebody has looked it up."""
    from fbr_e_invoicing.api.fbr_client import UNCONFIRMED
    from fbr_e_invoicing.api.fbr_queue import delete_item

    rows = frappe.get_all(
        "FBR Queue",
        filters={"company": company, "status": status},
        fields=["name", "document_type", "document_name", "failure_type"],
    )
    names = [row.name for row in rows if row.failure_type != UNCONFIRMED or _was_test(row)]
    for name in names:
        delete_item(name)
    return len(names)


def _was_test(item):
    """Whether the last attempt to send this invoice went to FBR's test system."""
    return bool(
        frappe.db.get_value(
            "FBR Logs",
            {"document_type": item.document_type, "document_name": item.document_name},
            "sandbox",
            order_by="submitted_at desc",
        )
    )


def get_setup_steps(company):
    """[{title, help, done, route, field}] in the order in which they are best done.

    `field` is the place on the form of the route, if there is one.
    """
    from fbr_e_invoicing.api.build_fbr_payload import get_address_text
    from fbr_e_invoicing.api.fbr_letterhead import get_missing_details
    from fbr_e_invoicing.api.fbr_reference import normalise_tax_id

    doc = frappe.get_cached_doc("Company", company)
    form = ["Form", "Company", company]
    mode = get_mode(company)
    items = count_items_without_data()
    missing = get_missing_details(doc)
    integrator = get_integrator(company)
    if integrator:
        about_token = _("What {0} gave you to send invoices with.").format(integrator.name)
    else:
        about_token = _("PRAL gives it out once you have chosen it in IRIS, under Digital Invoicing.")
    about_integrator = _(
        "In IRIS, choose who passes your invoices on to FBR: PRAL or another licensed integrator. If it is "
        "another one, choose it on the FBR tab as well."
    )
    choose_formats = _(
        "What you print has to show FBR's logo and QR code. Open {0} and click Choose Print Formats."
    ).format(SETTINGS)
    steps = [
        (
            _("Tax ID"),
            _("The NTN or CNIC the Company is registered with."),
            bool(normalise_tax_id(doc.tax_id)),
            form,
            "tax_id",
        ),
        (
            _("Province"),
            _("The province the Company sells from."),
            bool(doc.get("custom_province")),
            form,
            "custom_province",
        ),
        (
            _("Address"),
            _("FBR wants the address of the seller on every invoice."),
            bool(get_address_text("Company", company)),
            form,
            "address_html",
        ),
        (
            _("Enable FBR Digital Invoicing"),
            _("On the FBR tab of the Company. Start with the Mode Sandbox Testing."),
            is_fbr_enabled(company) and bool(mode),
            form,
            "custom_fbr_mode" if is_fbr_enabled(company) else "custom_fbr_enabled",
        ),
        (
            _("Licensed Integrator"),
            about_integrator,
            bool(integrator or get_token(company)),
            form,
            "custom_fbr_integrator",
        ),
        (
            _("{0} Token").format(_(mode) if mode else ""),
            about_token,
            bool(get_token(company)),
            form,
            "custom_fbr_production_token" if mode == PRODUCTION else "custom_fbr_sandbox_token",
        ),
        (
            _("HS Codes and Units"),
            _("Fetch FBR's lists on FBR E-Invoicing Setup."),
            bool(frappe.db.get_value("HS Code", {})),
            ["Form", SETTINGS],
            "fetch_master_data",
        ),
        (
            _("Items"),
            _("Items for sale without an HS Code or Sale Type: {0}. FBR Data Check lists them.").format(items)
            if items
            else _("All items for sale have an HS Code and a Sale Type."),
            not items,
            ["query-report", "FBR Data Check", {"check_for": "Items"}],
            None,
        ),
        (
            _("Print Formats"),
            choose_formats,
            has_print_formats(company),
            ["Form", SETTINGS],
            "choose_print_formats",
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
            next(iter(missing.values()), None),
        ),
        (
            _("Test Invoice"),
            _("Submit an invoice and post it to FBR's test system."),
            is_production(company)
            or bool(frappe.db.exists("FBR Logs", {"company": company, "status": "Success"})),
            ["List", "Sales Invoice"],
            None,
        ),
        (
            _("Go Live"),
            _("Enter the token for Production and change the Mode."),
            is_fbr_enabled(company) and is_production(company),
            form,
            "custom_fbr_mode",
        ),
    ]
    if "System Manager" not in frappe.get_roles():
        # Its buttons change the whole site.
        ask = _("Ask a System Manager to do it.")
        steps = [
            (title, f"{text} {ask}" if route[-1] == SETTINGS else text, done, route, field)
            for title, text, done, route, field in steps
        ]
    return [
        {"title": cstr(title).strip(), "help": text, "done": bool(done), "route": route, "field": field}
        for title, text, done, route, field in steps
    ]


def count_items_without_data():
    return frappe.get_all(
        "Item",
        filters={"disabled": 0, "is_sales_item": 1, "has_variants": 0},
        or_filters={"custom_hs_code": ["is", "not set"], "custom_sale_type": ["is", "not set"]},
        fields=[{"COUNT": "name", "as": "items"}],
        order_by=None,
    )[0]["items"]


def has_print_formats(company):
    """Everything this Company prints for its customers shows FBR's logo and QR code."""
    return shows_qr_code(get_default_format("Sales Invoice")) and not get_tills_without_qr_code(company)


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
