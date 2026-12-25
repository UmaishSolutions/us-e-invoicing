# Copyright (c) 2027, Umaish Solutions and contributors
# For license information, please see license.txt

"""The sales of a period with the taxes charged on them, one line per item.

Amounts are in company currency. Returns are negative, and what an advance receipt invoice has
covered is only listed there.
"""

import frappe
from frappe import _
from frappe.utils import cint, create_batch, cstr, flt

from fbr_e_invoicing.api.build_fbr_payload import get_in_sales_tax_mode, get_note_type, get_rate_details
from fbr_e_invoicing.api.fbr_advance import get_advance_share
from fbr_e_invoicing.api.fbr_annex import ANNEX_C, COLUMNS, get_annex_c, get_annex_columns
from fbr_e_invoicing.api.fbr_customs import get_abroad
from fbr_e_invoicing.api.fbr_reference import get_buyer_identity, normalise_province
from fbr_e_invoicing.api.fbr_retail_price import get_retail_value, get_row_price
from fbr_e_invoicing.api.fbr_status import (
    NOT_FOR_FBR,
    NOTHING_TO_REPORT,
    RETURN_NOT_SENT,
    SUPPORTED_DOCTYPES,
    get_fbr_status,
    get_invoice_number,
    is_till_sale,
)
from fbr_e_invoicing.api.fbr_tax import (
    CLIMATE_LEVY,
    EXTRA_TAX,
    FED,
    FURTHER_TAX,
    NEV_LEVY,
    PETROLEUM_LEVY,
    SALES_TAX,
    SALES_TAX_WITHHELD,
    SERVICE_TAX,
    classify_output_tax,
    get_item_taxes,
    get_template_rates,
)
from fbr_e_invoicing.utils import get_children, get_report_column, is_fbr_enabled

LEVY_COLUMNS = {
    "petroleum_levy": PETROLEUM_LEVY,
    "climate_levy": CLIMATE_LEVY,
    "nev_levy": NEV_LEVY,
}
TAX_COLUMNS = {
    "sales_tax": SALES_TAX,
    "service_tax": SERVICE_TAX,
    "further_tax": FURTHER_TAX,
    "extra_tax": EXTRA_TAX,
    "fed": FED,
    "sales_tax_withheld": SALES_TAX_WITHHELD,
    **LEVY_COLUMNS,
}
# What the buyer pays on top of the value
CHARGED = ("sales_tax", "service_tax", "further_tax", "extra_tax", "fed", *LEVY_COLUMNS)
GOODS, SERVICES = "Goods", "Services"
DOCSTATUS = {"Draft": 0, "Cancelled": 2}
BATCH_SIZE = 500


def execute(filters=None):
    filters = frappe._dict(filters or {})
    is_annex = filters.layout == ANNEX_C
    columns = get_annex_columns(COLUMNS[ANNEX_C]) if is_annex else get_columns()
    if not (filters.company and filters.from_date and filters.to_date):
        return columns, []
    frappe.has_permission("Company", "read", doc=filters.company, throw=True)
    data = get_data(filters)
    if not is_annex:
        columns = get_columns([field for field in LEVY_COLUMNS if any(row[field] for row in data)])
    summary = get_summary(data)
    return columns, get_annex_c(filters.company, data) if is_annex else data, None, None, summary


def get_columns(levies=()):
    """`levies`: the fields of those that are charged. Few Companies sell petroleum or vehicles."""

    def amount(label, fieldname, width=110):
        currency = "Company:company:default_currency"
        return get_report_column(label, fieldname, width, fieldtype="Currency", options=currency)

    return [
        get_report_column(_("Type"), "doctype", 110),
        get_report_column(_("Invoice"), "name", 170, fieldtype="Dynamic Link", options="doctype"),
        get_report_column(_("Date"), "posting_date", 100, fieldtype="Date"),
        get_report_column(_("Customer"), "customer", 150, fieldtype="Link", options="Customer"),
        get_report_column(_("Name of Buyer"), "customer_name", 180),
        get_report_column(_("NTN / CNIC"), "buyer_tax_id", 120),
        get_report_column(_("Registration"), "registration", 110),
        get_report_column(_("Province"), "province", 140),
        get_report_column(_("Item"), "item_name", 160),
        get_report_column(_("HS Code"), "hs_code", 100, fieldtype="Link", options="HS Code"),
        get_report_column(_("Sale Type"), "sale_type", 180),
        get_report_column(_("Quantity"), "qty", 90, fieldtype="Float", disable_total=1),
        # Not a link: in version 16.0 the report would be closed to users who may not read UOM.
        get_report_column(_("UOM"), "uom", 80),
        get_report_column(_("Rate"), "rate", 70, fieldtype="Percent", disable_total=1),
        amount(_("Value Excl. Sales Tax"), "value", 140),
        # What the sales tax on 3rd Schedule goods is charged on.
        amount(_("Retail Value"), "retail_value"),
        amount(_("Sales Tax"), "sales_tax"),
        # Provincial: each province has a return of its own.
        amount(_("Sales Tax on Services"), "service_tax", 170),
        amount(_("Further Tax"), "further_tax"),
        amount(_("Extra Tax"), "extra_tax"),
        amount(_("FED"), "fed"),
        *(amount(_(LEVY_COLUMNS[field]), field, 150) for field in levies),
        amount(_("Total"), "total", 130),
        amount(_("Sales Tax Withheld"), "sales_tax_withheld", 140),
        get_report_column(_("FBR Status"), "fbr_status", 120),
        get_report_column(_("FBR Invoice Number"), "fbr_invoice_number", 220),
    ]


def get_data(filters, ignore_permissions=False):
    """`ignore_permissions`: for sums of the whole Company, such as those of a tax return."""
    rows = []
    for doctype in SUPPORTED_DOCTYPES:
        if not (ignore_permissions or frappe.has_permission(doctype, "read")):
            continue
        invoices = _get_invoices(doctype, filters, ignore_permissions)
        for start in range(0, len(invoices), BATCH_SIZE):
            rows.extend(_get_rows(doctype, invoices[start : start + BATCH_SIZE]))
    if province := normalise_province(filters.province):
        rows = [row for row in rows if row.province == province]
    if filters.sales_tax_on:
        rows = [row for row in rows if row.sales_tax_on == filters.sales_tax_on]
    if filters.fbr_status:
        rows = [row for row in rows if row.fbr_status == filters.fbr_status]
    return sorted(rows, key=lambda row: (row.posting_date, row.name))


def get_federal_sales_tax(row):
    """Of one of these rows, with the excise duty that is collected as if it was sales tax"""
    return row.sales_tax + get_in_sales_tax_mode(row.sale_type, row.fed)


def get_excise_duty(row):
    """The rest of it"""
    return flt(row.fed - get_in_sales_tax_mode(row.sale_type, row.fed), 2)


def _get_invoices(doctype, filters, ignore_permissions):
    conditions = {
        "company": filters.company,
        "docstatus": DOCSTATUS.get(filters.report_status, 1),
        "is_opening": ["!=", "Yes"],
        "posting_date": ["between", [filters.from_date, filters.to_date]],
    }
    if filters.customer:
        conditions["customer"] = filters.customer
    if doctype == "Sales Invoice":
        # Their POS Invoices are listed one by one.
        conditions["is_consolidated"] = 0
    return frappe.get_list(
        doctype,
        filters=conditions,
        fields=_get_fields(doctype),
        order_by="posting_date asc, name asc",
        ignore_permissions=ignore_permissions,
    )


def _get_fields(doctype):
    return [
        "name",
        "company",
        "posting_date",
        "customer",
        "customer_name",
        "customer_address",
        "shipping_address_name",
        "currency",
        "tax_category",
        "conversion_rate",
        "is_return",
        *(("is_debit_note", "is_created_using_pos") if doctype == "Sales Invoice" else ()),
        "return_against",
        "custom_submit_to_fbr",
        "custom_province",
        "custom_fbr_buyer_province",
        "custom_fbr_status",
        "custom_fbr_invoice_number",
        "custom_fbr_note_reason",
        "custom_fbr_sandbox",
    ]


def get_rows_of(doctype, names):
    """The same rows for these invoices, whatever their dates are. Who asks may read what follows them."""
    rows = []
    for batch in create_batch(sorted(names), BATCH_SIZE):
        invoices = frappe.get_all(doctype, filters={"name": ["in", batch]}, fields=_get_fields(doctype))
        rows.extend(_get_rows(doctype, invoices))
    return rows


def get_export_invoices(company, from_date, to_date, ignore_permissions=False):
    """The names of the Sales Invoices for what went abroad."""
    filters = frappe._dict(company=company, from_date=from_date, to_date=to_date)
    if not (ignore_permissions or frappe.has_permission("Sales Invoice", "read")):
        return []
    invoices = [
        row for row in _get_invoices("Sales Invoice", filters, ignore_permissions) if not cint(row.is_return)
    ]
    abroad = get_abroad("Sales Invoice", invoices)
    return [invoice.name for invoice in invoices if invoice.name in abroad]


def _get_kind(invoice):
    return get_note_type(invoice) or ("Credit Note" if cint(invoice.is_return) else "Sale Invoice")


def _get_rows(doctype, invoices):
    names = [invoice.name for invoice in invoices]
    children = {
        fieldname: get_children(doctype, fieldname, names, CHILD_FIELDS[fieldname])
        for fieldname in ("items", "taxes", "item_wise_tax_details")
    }
    customers = {
        row.name: row
        for row in frappe.get_all(
            "Customer",
            filters={"name": ["in", list({invoice.customer for invoice in invoices})]},
            fields=["name", "tax_id", "ntn", "nic", "custom_fbr_registration_type", "custom_province"],
        )
    }
    abroad = get_abroad(doctype, invoices)
    enabled = bool(invoices) and is_fbr_enabled(invoices[0].company)

    for invoice in invoices:
        doc = frappe._dict(
            invoice, doctype=doctype, **{field: rows[invoice.name] for field, rows in children.items()}
        )
        customer = customers.get(invoice.customer) or frappe._dict()
        tax_id, registration = get_buyer_identity(customer)
        item_taxes = get_item_taxes(doc, classify_output_tax)
        for item in doc["items"]:
            left = 1 - get_advance_share(item)
            if not left:
                continue
            taxes = item_taxes[item.name]
            # Debit notes raise the value. A discount can be a line of its own, below zero. What is
            # free has no value, but it can have tax.
            value = flt(item.base_net_amount)
            is_service = SERVICE_TAX in taxes["amounts"]
            tax = SERVICE_TAX if is_service else SALES_TAX
            sign = -1 if value < 0 or (not value and cint(invoice.is_return)) else 1
            details = get_rate_details(item)
            row = frappe._dict(
                doctype=doctype,
                kind=_get_kind(invoice),
                seller_province=normalise_province(invoice.custom_province),
                return_against=invoice.return_against,
                note_reason=invoice.custom_fbr_note_reason,
                item_row=item.name,
                # The row of the original invoice that this one takes back.
                original_row=item.get("sales_invoice_item") or item.get("pos_invoice_item"),
                item_code=item.item_code,
                is_fixed_asset=cint(item.is_fixed_asset),
                rate_text=details["custom_fbr_rate"],
                sro_schedule_no=details["custom_fbr_sro_schedule_no"],
                sro_item_serial_no=details["custom_fbr_sro_item_serial_no"],
                name=invoice.name,
                company=invoice.company,
                posting_date=invoice.posting_date,
                customer=invoice.customer,
                customer_name=invoice.customer_name,
                buyer_tax_id=tax_id,
                registration=registration,
                is_till_sale=is_till_sale(doc),
                province=normalise_province(invoice.custom_fbr_buyer_province)
                or normalise_province(invoice.tax_category)
                or normalise_province(customer.custom_province),
                item_name=item.item_name or item.item_code,
                hs_code=item.custom_hs_code,
                sale_type=item.custom_sale_type,
                qty=flt(item.qty) * left,
                uom=item.uom,
                sales_tax_on=SERVICES if is_service else GOODS,
                abroad=invoice.name in abroad,
                rate=taxes["rates"].get(tax)
                or get_template_rates(item.item_tax_template, classify_output_tax)[tax],
                fed_rate=taxes["rates"].get(FED),
                value=flt(flt(item.base_net_amount) * left, 2),
                retail_value=flt(get_retail_value(item, get_row_price(item)) * left, 2),
                fbr_status=get_fbr_status(invoice) if enabled else "",
                sandbox=cint(get_invoice_number(invoice) and invoice.custom_fbr_sandbox),
                fbr_invoice_number=get_invoice_number(invoice),
            )
            row.update({field: sign * taxes["amounts"][bucket] for field, bucket in TAX_COLUMNS.items()})
            row.total = flt(row.value + sum(row[field] for field in CHARGED), 2)
            yield row


CHILD_FIELDS = {
    "items": (
        "item_code",
        "item_name",
        "qty",
        "uom",
        "net_amount",
        "base_net_amount",
        "item_tax_rate",
        "item_tax_template",
        "conversion_factor",
        "custom_hs_code",
        "custom_sale_type",
        "custom_fbr_retail_price",
        "custom_fbr_advance_item",
        "custom_fbr_advance_qty",
        "custom_fbr_advance_value",
        "custom_fbr_rate",
        "custom_fbr_sro_schedule_no",
        "custom_fbr_sro_item_serial_no",
        "is_fixed_asset",
        "sales_invoice_item",
        "pos_invoice_item",
    ),
    "taxes": (
        "charge_type",
        "account_head",
        "rate",
        "base_tax_amount",
        "base_tax_amount_after_discount_amount",
        "dont_recompute_tax",
        "custom_fbr_advance_row",
    ),
    "item_wise_tax_details": ("item_row", "tax_row", "rate", "amount"),
}


def get_summary(data):
    missing = {
        row.name
        for row in data
        if not row.fbr_invoice_number
        and cstr(row.fbr_status) not in ("", NOT_FOR_FBR, RETURN_NOT_SENT, *NOTHING_TO_REPORT)
    }
    currency = frappe.get_cached_value("Company", data[0].company, "default_currency") if data else None
    return [
        {
            "label": label,
            "value": flt(sum(row[fieldname] for row in data), 2),
            "datatype": "Currency",
            "currency": currency,
        }
        for label, fieldname in (
            (_("Value Excl. Sales Tax"), "value"),
            (_("Sales Tax"), "sales_tax"),
            (_("Sales Tax on Services"), "service_tax"),
            (_("Further Tax"), "further_tax"),
        )
        # Most Companies sell no services.
        if fieldname != "service_tax" or any(row.service_tax for row in data)
    ] + [
        {
            "label": _("Invoices Not at FBR"),
            "value": len(missing),
            "datatype": "Int",
            "indicator": "Red" if missing else "Green",
        }
    ]
