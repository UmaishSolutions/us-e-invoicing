"""FBR's test cases, SN001 to SN028. Before a Company gets the token for Production, FBR's sandbox has to
accept the ones for its kind of business, which section 10 of the DI API specification lists.

PRAL has an example for each of them. The app fills it in with the seller's own data and sends it, so that
nobody has to make up items, customers and invoices for it. What was sent is kept in FBR Logs: the evidence
that Sales Tax General Order 46 of 2026 asks for.
"""

from time import perf_counter

import frappe
from frappe import _
from frappe.utils import cint, cstr, flt, now_datetime, nowdate
from frappe.utils.background_jobs import is_job_enqueued

from fbr_e_invoicing.api import fbr_client
from fbr_e_invoicing.api.build_fbr_payload import get_seller
from fbr_e_invoicing.api.fbr_errors import as_text, get_messages
from fbr_e_invoicing.api.fbr_reference import normalise_province, normalise_tax_id
from fbr_e_invoicing.api.fbr_status import ERROR, INVALID, VALID
from fbr_e_invoicing.api.fbr_submission import log_attempt
from fbr_e_invoicing.utils import get_configuration_error, is_production, read_data

TEST = "FBR Scenario Test"
ACTIVITY = "FBR Business Activity"
NOT_SENT, ACCEPTED, REJECTED, FAILED = "Not Sent", "Accepted", "Rejected", "Could Not Be Sent"
# The buyer of all examples
EXAMPLE_BUYER = {
    "buyer_name": "FERTILIZER MANUFAC IRS NEW",
    "buyer_province": "SINDH",
    "buyer_address": "Karachi",
}


# ============================================================
# WHICH ONES A COMPANY NEEDS
# ============================================================


def get_examples():
    """{scenario: PRAL's example}"""
    return read_data("scenarios")["scenarios"]


def get_required(company):
    """The test cases for what the Company does. All of them if that is not known."""
    sectors = read_data("scenarios")["business_activities"]
    required = set()
    for row in get_activities(company):
        required.update(sectors.get(row.business_activity, {}).get(row.sector, "").split())
    return sorted(required) or sorted(get_examples())


def get_activities(company):
    return frappe.get_all(
        ACTIVITY,
        filters={"parenttype": "Company", "parent": company},
        fields=["business_activity", "sector"],
        order_by="idx",
    )


def get_evidence(company):
    """{scenario: the first invoice that FBR's test system accepted for it}. Invoices of the sandbox can be
    deleted before a Company goes live, and their logs go with them. The tests stay."""
    evidence = {}
    for row in frappe.get_all(
        "FBR Logs",
        filters={"company": company, "sandbox": 1, "status": "Success", "scenario_id": ["is", "set"]},
        fields=["scenario_id", "document_name", "fbr_invoice_number", "submitted_at"],
        order_by="submitted_at asc",
    ):
        evidence.setdefault(row.scenario_id, row)
    for row in frappe.get_all(
        TEST,
        filters={"company": company, "status": ACCEPTED},
        fields=["scenario_id", "name as document_name", "fbr_invoice_number", "sent_on as submitted_at"],
    ):
        evidence.setdefault(row.scenario_id, row)
    return evidence


# ============================================================
# PREPARING THEM
# ============================================================


def get_test_name(company, scenario):
    return f"{scenario}-{frappe.get_cached_value('Company', company, 'abbr')}"


def fill_in_example(doc):
    """What PRAL's example has. Seller and date are those of the day on which it is sent."""
    example = get_examples()[doc.scenario_id]
    doc.update(dict.fromkeys(("sales_tax_withheld", "further_tax", "extra_tax", "fed", "discount"), 0))
    doc.update(dict.fromkeys(("sro_schedule_no", "sro_item_serial_no"), None))
    doc.update({key: value for key, value in example.items() if key != "sale_type"})
    doc.update(EXAMPLE_BUYER)
    doc.item_description = example["title"]
    doc.sale_type = frappe.db.get_value("FBR Sale Type", {"scenario_id": doc.scenario_id, "shipped": 1})


def make_tests(company):
    """{scenario: name} of the tests that the Company needs. Those that are missing are added."""
    names = dict(
        frappe.get_all(TEST, filters={"company": company}, fields=["scenario_id", "name"], as_list=True)
    )
    for scenario in get_required(company):
        if scenario not in names:
            doc = frappe.get_doc(doctype=TEST, company=company, scenario_id=scenario).insert()
            names[scenario] = doc.name
    return names


# ============================================================
# SENDING THEM
# ============================================================


def get_payload(doc):
    """What FBR gets, with the same fields as an invoice"""
    seller = get_seller(doc.company, frappe.get_cached_value("Company", doc.company, "custom_province"))
    taxes = [flt(doc.get(field), 2) for field in ("sales_tax", "further_tax", "extra_tax", "fed")]
    return {
        "invoiceType": "Sale Invoice",
        "invoiceDate": nowdate(),
        **seller,
        "buyerNTNCNIC": normalise_tax_id(doc.buyer_tax_id),
        "buyerBusinessName": doc.buyer_name,
        "buyerProvince": normalise_province(doc.buyer_province),
        "buyerAddress": doc.buyer_address,
        "buyerRegistrationType": doc.buyer_registration_type,
        "invoiceRefNo": "",
        "items": [
            {
                "hsCode": cstr(doc.hs_code).strip(),
                "productDescription": doc.item_description,
                "rate": cstr(doc.rate).strip(),
                "uoM": cstr(doc.uom).strip(),
                "quantity": flt(doc.quantity, 4),
                "totalValues": flt(flt(doc.value) + sum(taxes), 2),
                "valueSalesExcludingST": flt(doc.value, 2),
                "fixedNotifiedValueOrRetailPrice": flt(doc.retail_price, 2),
                "salesTaxApplicable": flt(doc.sales_tax, 2),
                "salesTaxWithheldAtSource": flt(doc.sales_tax_withheld, 2),
                "extraTax": flt(doc.extra_tax, 2) or "",
                "furtherTax": flt(doc.further_tax, 2),
                "sroScheduleNo": cstr(doc.sro_schedule_no).strip(),
                "fedPayable": flt(doc.fed, 2),
                "discount": flt(doc.discount, 2),
                "saleType": get_examples()[doc.scenario_id]["sale_type"],
                "sroItemSerialNo": cstr(doc.sro_item_serial_no).strip(),
            }
        ],
        "scenarioId": doc.scenario_id,
    }


def _check_access(company):
    frappe.has_permission(TEST, "write", throw=True)
    frappe.has_permission("Company", "read", doc=company, throw=True)
    if is_production(company):
        frappe.throw(
            _("{0} reports to FBR for real. The test cases only go to FBR's test system.").format(company)
        )
    if error := get_configuration_error(company):
        frappe.throw(error)


def _send(doc):
    """Send one of them to the sandbox and keep what it says. Returns how it failed, or ''."""
    started = perf_counter()
    payload = get_payload(doc)
    result = fbr_client.send(doc.company, payload, sandbox_only=True)
    failure_type, response = result["failure_type"], result["response"]
    status = ACCEPTED if not failure_type else REJECTED if failure_type in fbr_client.REJECTED else FAILED
    message = as_text(get_messages(response)) or result["error"]
    if failure_type == fbr_client.UNCONFIRMED:
        # Nobody has to look for a test in IRIS.
        message = _("FBR's answer did not arrive. Send it again.")
    doc.update(
        {
            "status": status,
            "sent_on": now_datetime(),
            "fbr_invoice_number": cstr(response.get("invoiceNumber")).strip() if status == ACCEPTED else None,
            "message": message if failure_type else None,
        }
    )
    doc.save()
    log_attempt(
        doc,
        {ACCEPTED: VALID, REJECTED: INVALID, FAILED: ERROR}[status],
        payload,
        response,
        sandbox=True,
        status_code=result.get("status_code"),
        attempt=1,
        processing_time=round((perf_counter() - started) * 1000, 2),
    )
    return failure_type


@frappe.whitelist(methods=["POST"])
def send_test(name: str):
    """Send one test case to the sandbox."""
    doc = frappe.get_doc(TEST, name)
    doc.check_permission("write")
    _check_access(doc.company)
    _send(doc)


@frappe.whitelist(methods=["POST"])
def check_test(name: str):
    """Let the sandbox check one test case without recording it."""
    doc = frappe.get_doc(TEST, name)
    doc.check_permission("write")
    _check_access(doc.company)
    result = fbr_client.send(doc.company, get_payload(doc), validate_only=True, sandbox_only=True)
    messages = get_messages(result["response"]) if result["failure_type"] else []
    return {
        "valid": not result["failure_type"],
        "messages": messages,
        "errors": as_text(messages).splitlines(),
    }


@frappe.whitelist(methods=["POST"])
def use_example(name: str):
    """Undo all changes: take PRAL's example again."""
    doc = frappe.get_doc(TEST, name)
    doc.check_permission("write")
    fill_in_example(doc)
    doc.save()


@frappe.whitelist(methods=["POST"])
def prepare_tests(company: str):
    """Add the test cases that the Company needs. Returns how many it has."""
    frappe.has_permission(TEST, "create", throw=True)
    frappe.has_permission("Company", "read", doc=company, throw=True)
    return len(make_tests(company))


@frappe.whitelist(methods=["POST"])
def send_tests(company: str, names: list[str] | str | None = None):
    """Send several in the background: `names`, or all that the sandbox has not accepted yet. Returns how
    many these are."""
    _check_access(company)
    frappe.has_permission(TEST, "create", throw=True)
    tests = make_tests(company)
    if names := frappe.parse_json(names):
        chosen = [name for name in tests.values() if name in names]
    else:
        accepted = get_evidence(company)
        chosen = [tests[scenario] for scenario in get_required(company) if scenario not in accepted]
    if chosen and not is_sending(company):
        frappe.enqueue(
            "fbr_e_invoicing.api.fbr_scenarios.send_in_background",
            queue="long",
            job_id=get_job_id(company),
            deduplicate=True,
            enqueue_after_commit=True,
            names=sorted(chosen),
        )
    return len(chosen)


def get_job_id(company):
    return f"fbr_scenario_tests::{company}"


def is_sending(company):
    return is_job_enqueued(get_job_id(company))


def send_in_background(names):
    for name in names:
        doc = frappe.get_doc(TEST, name)
        if is_production(doc.company):
            return
        failure_type = _send(doc)
        # What the sandbox has said stays, whatever happens to the next one.
        frappe.db.commit()  # nosemgrep
        if failure_type in fbr_client.NOT_SENT:
            # The others would fail for the same reason.
            return


def get_state(company):
    """[{scenario, title, sale_type, required, accepted, evidence, status, message, test}] of the test cases
    that the Company needs, and of others that the sandbox has accepted"""
    evidence, required = get_evidence(company), set(get_required(company))
    tests = {
        row.scenario_id: row
        for row in frappe.get_all(
            TEST, filters={"company": company}, fields=["name", "scenario_id", "status", "message"]
        )
    }
    names = dict(
        frappe.get_all("FBR Sale Type", filters={"shipped": 1}, fields=["scenario_id", "name"], as_list=True)
    )
    rows = []
    for scenario, example in get_examples().items():
        if scenario not in required and scenario not in evidence:
            continue
        test = tests.get(scenario) or frappe._dict()
        rows.append(
            {
                "scenario": scenario,
                "title": example["title"],
                "sale_type": names.get(scenario) or example["sale_type"],
                "required": scenario in required,
                "accepted": scenario in evidence,
                "evidence": evidence.get(scenario),
                "status": test.status or NOT_SENT,
                "message": cstr(test.message),
                "test": test.name,
            }
        )
    return rows


def get_overview(company):
    """For the dashboard"""
    return {
        "rows": get_state(company),
        "has_activities": bool(get_activities(company)),
        "is_sending": is_sending(company),
        "may_send": bool(frappe.has_permission(TEST, "create")),
    }


def count_open(company):
    """How many test cases the sandbox has not accepted yet"""
    return cint(len(set(get_required(company)) - set(get_evidence(company))))
