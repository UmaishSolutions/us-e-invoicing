# Copyright (c) 2027, Umaish Solutions and contributors
# For license information, please see license.txt

"""Items, customers, tax templates and tills whose invoices FBR would reject, and why. And items for which
the law names a sale type that they do not have."""

import re

import frappe
from frappe import _
from frappe.utils import cint, flt, formatdate

from fbr_e_invoicing.api.build_fbr_payload import get_name_at_fbr
from fbr_e_invoicing.api.fbr_precheck import describe_end, needs_sro
from fbr_e_invoicing.api.fbr_provisions import (
    BY_LAW,
    IMPORTS,
    RATE,
    ProvisionIndex,
    get_provisions,
    is_in_force,
)
from fbr_e_invoicing.api.fbr_purchase import classify_input_tax, is_unknown_input_tax
from fbr_e_invoicing.api.fbr_reference import (
    BUYER_TAX_ID_LENGTHS,
    get_buyer_identity,
    get_known_uoms,
    map_uom,
    normalise_province,
    normalise_tax_id,
)
from fbr_e_invoicing.api.fbr_retail_price import is_third_schedule
from fbr_e_invoicing.api.fbr_tax import FED, SALES_TAX, classify_tax_account
from fbr_e_invoicing.master_data import UP_TO_DATE
from fbr_e_invoicing.pakistan_tax_setup import get_former_rates
from fbr_e_invoicing.utils import get_report_column, get_setting, resolve_company

ITEMS, SALE_TYPES, CUSTOMERS, TAX_TEMPLATES = "Items", "Sale Types", "Customers", "Tax Templates"
HS_CODE = re.compile(r"\d{4}\.\d{4}")
# These sale types follow from the goods. The others depend on who sells, who buys, or what is done for whom.
SCENARIOS_OF_GOODS = {
    "SN001", "SN002", "SN005", "SN006", "SN008", "SN015", "SN020", "SN021", "SN022", "SN023", "SN024",
    "SN025", "SN026", "SN027", "SN028",
}  # fmt: skip


def execute(filters=None):
    filters = frappe._dict(filters or {})
    company = filters.company or resolve_company()
    check = {
        ITEMS: _check_items,
        SALE_TYPES: _check_sale_types,
        CUSTOMERS: _check_customers,
        TAX_TEMPLATES: _check_tax_templates,
    }.get(filters.check_for or ITEMS)
    if not check:
        return [], []
    doctype = _get_doctype(filters.check_for)
    if not frappe.has_permission(doctype, "read"):
        return [], [], _("Your roles do not let you read {0}.").format(_(doctype))
    columns, rows = check(company, filters)
    data, examined = [], 0
    for row, problems in rows:
        examined += 1
        if problems:
            row.problems = " ".join(problems)
            data.append(row)
    if data:
        return columns, data
    if not examined:
        return columns, data, _("There is nothing to check.")
    if filters.check_for == SALE_TYPES:
        return columns, data, _("The law names none of these items under another Sale Type.")
    return columns, data, _("Nothing is missing here.")


def _get_doctype(check_for):
    return {CUSTOMERS: "Customer", TAX_TEMPLATES: "Sales Taxes and Charges Template"}.get(check_for, "Item")


def _get_columns(*columns, label=None):
    return [*columns, get_report_column(label or _("What Is Missing"), "problems", 520)]


# ============================================================
# ITEMS
# ============================================================


def _get_item_columns():
    return [
        get_report_column(_("Item"), "name", 170, "Link", "Item"),
        get_report_column(_("Item Name"), "item_name", 200),
        get_report_column(_("Item Group"), "item_group", 130, "Link", "Item Group"),
        get_report_column(_("HS Code"), "custom_hs_code", 100, "Link", "HS Code"),
        get_report_column(_("Sale Type"), "custom_sale_type", 200, "Link", "FBR Sale Type"),
    ]


def _get_items(filters):
    """(items for sale, {sale type: its scenario})"""
    conditions = {"disabled": 0, "is_sales_item": 1, "has_variants": 0}
    if filters.item_group:
        conditions["item_group"] = ["descendants of (inclusive)", filters.item_group]
    items = frappe.get_list(
        "Item",
        filters=conditions,
        fields=[
            "name",
            "item_name",
            "item_group",
            "stock_uom",
            "custom_hs_code",
            "custom_sale_type",
            "custom_fbr_rate",
            "custom_fbr_retail_price",
            "custom_fbr_sro_schedule_no",
            "custom_fbr_sro_item_serial_no",
        ],
        order_by="item_group asc, name asc",
    )
    return items, dict(frappe.get_all("FBR Sale Type", fields=["name", "scenario_id"], as_list=True))


def _check_items(company, filters):
    items, scenarios = _get_items(filters)
    units = _get_unknown_units({item.stock_uom for item in items})
    province = normalise_province(company and frappe.get_cached_value("Company", company, "custom_province"))
    return _get_columns(*_get_item_columns()), [
        (item, _get_item_problems(item, scenarios, units, province)) for item in items
    ]


def _get_item_problems(item, scenarios, unknown_units, province):
    problems = []
    if not item.custom_hs_code:
        problems.append(_("HS Code."))
    elif not HS_CODE.fullmatch(item.custom_hs_code):
        problems.append(_("The HS Code must look like 0000.0000."))
    scenario = scenarios.get(item.custom_sale_type)
    if not item.custom_sale_type:
        problems.append(_("Sale Type."))
    elif is_third_schedule(item.custom_sale_type) and not flt(item.custom_fbr_retail_price):
        problems.append(_("FBR Retail Price: the tax on 3rd Schedule goods is calculated from it."))
    elif needs_sro(scenario, province) and not (
        item.custom_fbr_sro_schedule_no and item.custom_fbr_sro_item_serial_no
    ):
        problems.append(_("SRO / Schedule No and SRO Item Serial No."))
    if item.stock_uom in unknown_units:
        problems.append(_("FBR has no unit {0}. Enter FBR's name for it on the UOM.").format(item.stock_uom))
    return problems


def _get_unknown_units(units):
    """Units that FBR does not know. Nothing can be said before its list has been fetched."""
    if get_setting("master_data_status") != UP_TO_DATE:
        return set()
    known = get_known_uoms()
    return {uom for uom in units if uom and map_uom(uom).casefold() not in known}


def _check_sale_types(company, filters):
    items, scenarios = _get_items(filters)
    columns = _get_columns(
        *(column for column in _get_item_columns() if column["fieldname"] != "item_group"),
        get_report_column(_("Provision"), "provision", 190, "Link", "FBR Provision"),
        get_report_column(_("Its Sale Type"), "its_sale_type", 200, "Link", "FBR Sale Type"),
        label=_("What the Law Says"),
    )
    provisions = get_provisions(about=RATE, applies_to=["!=", IMPORTS], sale_type=["is", "set"])
    index = ProvisionIndex([row for row in provisions if is_in_force(row)])
    return columns, [(item, _get_hints_of_law(item, scenarios, index)) for item in items]


def _get_hints_of_law(item, scenarios, index):
    """The provisions that name the HS Code of an item, if it has the sale type of none of them"""
    end = describe_end(item.custom_fbr_sro_schedule_no, item.custom_fbr_sro_item_serial_no)
    hints = [f"{end}."] if end else []
    if item.custom_sale_type and scenarios.get(item.custom_sale_type) not in SCENARIOS_OF_GOODS:
        return hints
    name = get_name_at_fbr(item.custom_sale_type)
    found = [provision for provision, how in index.find_by_code(item.custom_hs_code) if how == BY_LAW]
    if not found or any(get_name_at_fbr(provision.sale_type) == name for provision in found):
        return hints
    first = found[0]
    item.update(
        {
            "provision": first.name,
            "its_sale_type": first.sale_type,
            # For Fill In for Selected
            "law": {
                field: first[field] for field in ("sale_type", "fbr_rate", "sro_schedule_no", "serial_no")
            },
        }
    )
    return [*hints, *(_describe_provision(provision) for provision in found)]


def _describe_provision(provision):
    parts = [f"{provision.name}: {provision.description}", provision.rate, provision.conditions]
    return " ".join(f"{part.rstrip('.')}." for part in parts if part)


# ============================================================
# CUSTOMERS
# ============================================================


def _check_customers(company, filters):
    columns = _get_columns(
        get_report_column(_("Customer"), "name", 180, "Link", "Customer"),
        get_report_column(_("Customer Name"), "customer_name", 200),
        get_report_column(_("Customer Group"), "customer_group", 130, "Link", "Customer Group"),
        get_report_column(_("NTN / CNIC"), "tax_id", 130),
        get_report_column(_("Registration"), "custom_fbr_registration_type", 110),
        get_report_column(_("Province"), "custom_province", 140, "Link", "Province"),
    )
    customers = frappe.get_list(
        "Customer",
        filters={"disabled": 0},
        fields=[
            "name",
            "customer_name",
            "customer_group",
            "tax_id",
            "ntn",
            "nic",
            "custom_fbr_registration_type",
            "custom_province",
        ],
        order_by="name asc",
    )
    with_address = set(
        frappe.get_all(
            "Dynamic Link",
            filters={"parenttype": "Address", "link_doctype": "Customer"},
            pluck="link_name",
        )
    )
    company_tax_id = normalise_tax_id(frappe.db.get_value("Company", company, "tax_id")) if company else ""
    rows = []
    for customer in customers:
        customer.tax_id, customer.registration = get_buyer_identity(customer)
        problems = _get_customer_problems(customer, customer.name in with_address, company_tax_id)
        rows.append((customer, problems))
    return columns, rows


def _get_customer_problems(customer, has_address, company_tax_id):
    problems = []
    registered = customer.registration == "Registered"
    if not normalise_province(customer.custom_province):
        problems.append(_("Province."))
    if customer.tax_id and len(customer.tax_id) not in BUYER_TAX_ID_LENGTHS:
        problems.append(_("The tax number is not an NTN with 7 or a CNIC with 13 characters."))
    elif registered and not customer.tax_id:
        problems.append(_("NTN or CNIC: the customer is registered."))
    elif customer.tax_id and customer.tax_id == company_tax_id:
        problems.append(_("The tax number is the one of the Company."))
    if registered and not has_address:
        problems.append(_("Address."))
    return problems


# ============================================================
# TAX TEMPLATES
# ============================================================


def _check_tax_templates(company, filters):
    columns = _get_columns(
        get_report_column(_("Type"), "doctype", 210),
        get_report_column(_("Template"), "name", 260, "Dynamic Link", "doctype"),
        get_report_column(_("Tax Category"), "tax_category", 160, "Link", "Tax Category"),
        get_report_column(_("Sales Tax"), "rate", 90, "Percent"),
    )
    return columns, [
        *_check_sales_templates(company),
        *_check_item_templates(company),
        *_check_purchase_templates(company),
        *_check_tills(company),
    ]


def _describe_former_rate(row):
    return _("The standard rate on services in {0} is {1}% since {2}, no longer {3}%.").format(
        _(row["label"]), f"{row['rate']:g}", formatdate(row["since"]), f"{row['former_rate']:g}"
    )


def _check_sales_templates(company):
    doctype = "Sales Taxes and Charges Template"
    former_rates = {row["tax_category"]: row for row in get_former_rates()}
    for template in frappe.get_list(
        doctype, filters={"company": company, "disabled": 0}, fields=["name", "tax_category"], order_by="name"
    ):
        rows = frappe.get_all(
            "Sales Taxes and Charges",
            filters={"parent": template.name, "parenttype": doctype},
            fields=["account_head", "rate"],
            order_by="idx",
        )
        charged = [
            row for row in rows if classify_tax_account(row.account_head) == SALES_TAX and flt(row.rate)
        ]
        problems = []
        if len(charged) > 1:
            problems.append(
                _("Charges {0} sales taxes on every item: {1}. Keep only the one that applies.").format(
                    len(charged), ", ".join(f"{row.account_head} {flt(row.rate):g}%" for row in charged)
                )
            )
        former = former_rates.get(normalise_province(template.tax_category))
        if former and former["former_rate"] in [flt(row.rate) for row in charged]:
            problems.append(_describe_former_rate(former))
        template.update(doctype=doctype, rate=sum(flt(row.rate) for row in charged))
        yield template, problems


def _check_item_templates(company):
    if not frappe.has_permission("Item Tax Template", "read"):
        return
    former_rates = {row["former_sales_account"]: row for row in get_former_rates()}
    for template in frappe.get_list(
        "Item Tax Template", filters={"company": company, "disabled": 0}, fields=["name"], order_by="name"
    ):
        rows = frappe.get_all(
            "Item Tax Template Detail", filters={"parent": template.name}, fields=["tax_type", "tax_rate"]
        )
        # What is paid on purchases is an asset, and FBR does not hear about it from an invoice.
        accounts = [row.tax_type for row in rows if _is_output_tax(row.tax_type)]
        if not accounts:
            continue
        problems = []
        if not {SALES_TAX, FED}.intersection(classify_tax_account(account) for account in accounts):
            problems.append(
                _("No sales tax for FBR. If {0} is one, choose its FBR Tax Type on the Account.").format(
                    ", ".join(accounts)
                )
            )
        for row in rows:
            former = former_rates.get(frappe.get_cached_value("Account", row.tax_type, "account_name"))
            if former and flt(row.tax_rate) == former["former_rate"]:
                problems.append(_describe_former_rate(former))
        template.update(doctype="Item Tax Template", rate=sum(flt(row.tax_rate) for row in rows))
        yield template, problems


def _check_purchase_templates(company):
    doctype = "Purchase Taxes and Charges Template"
    if not frappe.has_permission(doctype, "read"):
        return
    for template in frappe.get_list(
        doctype, filters={"company": company, "disabled": 0}, fields=["name", "tax_category"], order_by="name"
    ):
        rows = frappe.get_all(
            "Purchase Taxes and Charges",
            filters={
                "parent": template.name,
                "parenttype": doctype,
                "category": ["!=", "Valuation"],
                "add_deduct_tax": ["!=", "Deduct"],
            },
            fields=["account_head", "rate"],
            order_by="idx",
        )
        unknown = {row.account_head: None for row in rows if is_unknown_input_tax(row.account_head)}
        problems = []
        if unknown:
            problems.append(
                _(
                    "Not in the FBR Input Tax Report: {0}. If it is sales tax that you claim, choose its FBR Tax "
                    "Type on the Account."
                ).format(", ".join(unknown))
            )
        template.update(
            doctype=doctype,
            rate=sum(flt(row.rate) for row in rows if classify_input_tax(row.account_head) == SALES_TAX),
        )
        yield template, problems


def _check_tills(company):
    """A cashier cannot add a tax. ERPNext does it with the templates of the items, unless that is off."""
    if not frappe.has_permission("POS Profile", "read"):
        return
    adds_taxes = cint(frappe.db.get_single_value("Accounts Settings", "add_taxes_from_item_tax_template"))
    for profile in frappe.get_list(
        "POS Profile",
        filters={"company": company, "disabled": 0},
        fields=["name", "taxes_and_charges", "tax_category"],
        order_by="name",
    ):
        rows = frappe.get_all(
            "Sales Taxes and Charges",
            filters={
                "parent": profile.taxes_and_charges or "",
                "parenttype": "Sales Taxes and Charges Template",
            },
            fields=["account_head", "rate"],
        )
        charged = [row for row in rows if classify_tax_account(row.account_head) == SALES_TAX]
        problems = []
        if not charged and not adds_taxes:
            problems.append(
                _(
                    "Nothing adds sales tax at this till. If its goods are taxable, choose a Tax Template with "
                    "sales tax, or tick Automatically Add Taxes from Item Tax Template in the Accounts Settings."
                )
            )
        profile.update(doctype="POS Profile", rate=sum(flt(row.rate) for row in charged))
        yield profile, problems


def _is_output_tax(account):
    return frappe.get_cached_value("Account", account, "root_type") == "Liability"
