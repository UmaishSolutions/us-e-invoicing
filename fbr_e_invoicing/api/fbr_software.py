"""What a licensed integrator wants to have in writing before it takes on a customer, STGO 46 of 2026:
which software makes the invoices, a declaration that no sales are kept from FBR, and the evidence of the
tests in FBR's sandbox."""

import frappe
from frappe import _
from frappe.utils import cstr, format_date, format_datetime, get_url, nowdate

from fbr_e_invoicing.api.fbr_letterhead import get_letterhead
from fbr_e_invoicing.api.fbr_scenarios import get_activities, get_state
from fbr_e_invoicing.utils import get_integrator, get_mode

APP_NAMES = {"frappe": "Frappe Framework", "erpnext": "ERPNext", "fbr_e_invoicing": "Pak Compliance"}


def get_declaration(doc):
    """What the print of a Company shows."""
    title = _("INVOICING SOFTWARE AND DECLARATION")
    date = format_date(nowdate())
    owner = frappe._dict(doctype=doc.doctype, company=doc.name)
    tests = get_state(doc.name)
    required = [row for row in tests if row["required"]]
    return frappe._dict(
        letterhead=get_letterhead(owner, [title, (_("Date"), date)]),
        title=title,
        date=date,
        software=_get_software(doc),
        integrator=_get_integrator_facts(doc.name),
        terminals=_get_terminals(doc.name),
        tests=[
            {**row, "accepted_on": format_datetime(row["evidence"].submitted_at)}
            for row in tests
            if row["accepted"]
        ],
        accepted_count=sum(row["accepted"] for row in required),
        required_count=len(required),
    )


def _get_software(doc):
    versions = [
        f"{label} {frappe.get_attr(f'{app}.__version__')}"
        for app, label in APP_NAMES.items()
        if app in frappe.get_installed_apps()
    ]
    return _leave_out_empty(
        (_("Software"), versions),
        (
            _("Provider"),
            ["Frappe Technologies", frappe.get_hooks("app_publisher", app_name="fbr_e_invoicing")[0]],
        ),
        (_("Address of the System"), get_url()),
        (_("Mode"), _(get_mode(doc.name))),
        (_("Software Registration No"), cstr(doc.get("custom_fbr_software_registration_no"))),
    )


def _get_integrator_facts(company):
    activities = [
        f"{_(row.business_activity)} ({_(row.sector)})" if row.sector else _(row.business_activity)
        for row in get_activities(company)
    ]
    integrator = get_integrator(company)
    if not integrator:
        return _leave_out_empty((_("Licensed Integrator"), "PRAL"), (_("Business Activity"), activities))
    return _leave_out_empty(
        (_("Licensed Integrator"), integrator.name),
        (_("Licence No"), cstr(integrator.license_no)),
        (_("Contact"), [text for text in (integrator.contact_person, integrator.support_phone) if text]),
        (_("Business Activity"), activities),
    )


def _leave_out_empty(*rows):
    return [(label, value) for label, value in rows if value]


def _get_terminals(company):
    """For the point of sale of a Tier-1 retailer, the integrator also records each machine."""
    outlets = frappe.get_all("FBR Outlet", filters={"company": company}, pluck="name", order_by="name")
    if not outlets:
        return []
    return frappe.get_all(
        "FBR Outlet Terminal",
        filters={"parenttype": "FBR Outlet", "parent": ["in", outlets]},
        fields=[
            "parent as outlet",
            "terminal_id",
            "host_name",
            "serial_no",
            "mac_address",
            "operating_system",
        ],
        order_by="parent asc, idx asc",
    )
