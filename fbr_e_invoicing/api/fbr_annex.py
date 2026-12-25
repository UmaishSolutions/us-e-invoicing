"""Annex-A (purchases) and Annex-C (sales) of the sales tax return, with the columns that SRO 2271(I)/2026
gives them, in its order and with its names. One line per item, to compare with FBR's portal.

What only the portal knows stays empty, such as the status of a line or of the supplier's return.
The other annexes are in `fbr_more_annexes.py`, `fbr_duty_annexes.py`, `fbr_stock_annexes.py`,
`fbr_stock_statement.py` and `fbr_steel_statement.py`.
"""

import frappe
from frappe.utils import cint, create_batch, cstr, flt, formatdate

from fbr_e_invoicing.api.build_fbr_payload import RATE_FIELDS, format_rate, get_in_sales_tax_mode
from fbr_e_invoicing.api.fbr_purchase import (
    BATCH_SIZE,
    CANCELLED,
    MATCH_FIELD,
    NOT_IN_LIST,
    get_purchased_items,
)
from fbr_e_invoicing.api.fbr_reference import map_uom, normalise_province, normalise_tax_id
from fbr_e_invoicing.api.fbr_taxpayer import ACTIVE, INACTIVE, NOT_REGISTERED
from fbr_e_invoicing.utils import get_children, get_report_column

ANNEX_A, ANNEX_C = "Annex-A", "Annex-C"
TEXT, DATE, COUNT, NUMBER, MONEY = "Data", "Date", "Int", "Float", "Currency"
# FBR's own words, which are not translated: (name of the column, type)
COLUMNS = {
    ANNEX_A: (
        ("Sr. No.", TEXT),
        ("Fixed Assets/Capital Goods", TEXT),
        ("InAdmissible Creditable inputs", TEXT),
        ("Status", TEXT),
        ("Supplier Return Status", TEXT),
        ("Reason for Non Creditable Input", TEXT),
        ("Source Authority", TEXT),
        ("Claimed Authority", TEXT),
        ("Supplier Registration No.", TEXT),
        ("Supplier Name", TEXT),
        ("Supplier Type", TEXT),
        ("Buyer Registration No.", TEXT),
        ("Buyer Name", TEXT),
        ("Sales Origination Province", TEXT),
        ("Destination of Supply Province", TEXT),
        ("Document Type", TEXT),
        ("Document Number", TEXT),
        ("Document Date", DATE),
        ("Purchase Type", TEXT),
        ("Product Description", TEXT),
        ("HS Code", TEXT),
        ("Rate", TEXT),
        ("UoM", TEXT),
        ("Quantity/Electricity Units", NUMBER),
        ("Values of Purchases Excl. Sales Tax", MONEY),
        ("Sales Tax/FED in ST Mode", MONEY),
        ("Sales Tax Claimed in", TEXT),
        ("Fixed Notified Value or Retail Price/Toll Charges", MONEY),
        ("ST Withheld as WH Agent", MONEY),
        ("Extra Tax", MONEY),
        ("Further Tax", MONEY),
        ("Input Credit not Allowed", MONEY),
        ("FED Amount", MONEY),
        ("SRO No./Schedule No.", TEXT),
        ("Item Sr. No.", TEXT),
        ("Additional Sales Tax Rate", TEXT),
        ("Additional Sales Tax Amount SRO.1245(I)/2026", MONEY),
        ("APR Ref. No.", TEXT),
    ),
    ANNEX_C: (
        ("Fixed Assets/Capital Goods", TEXT),
        ("Sr. No.", TEXT),
        ("Status", TEXT),
        ("Source Authority", TEXT),
        ("Buyer Registration No", TEXT),
        ("Buyer Name", TEXT),
        ("Buyer Type", TEXT),
        ("Buyer Verification Status", TEXT),
        ("Supplier Registration No.", TEXT),
        ("Supplier Name", TEXT),
        ("Sale Origination Province", TEXT),
        ("Destination Province", TEXT),
        ("Sale Type", TEXT),
        ("Invoice Type", TEXT),
        ("Invoice No.", TEXT),
        ("Invoice Date", DATE),
        ("Product Description", TEXT),
        ("HS Code", TEXT),
        ("Rate", TEXT),
        ("Quantity", NUMBER),
        ("UoM", TEXT),
        ("Fixed/notified value or Retail Price/Toll Charges", MONEY),
        ("Value of Sales Excl. ST", MONEY),
        ("Sales Tax/FED in ST Mode", MONEY),
        ("ST Withheld at Source", MONEY),
        ("Extra Tax", MONEY),
        ("Further Tax", MONEY),
        ("Additional Sales Tax Rate", TEXT),
        ("Additional sales tax Ref. SRO.1245(I)/2026", MONEY),
        ("APR Ref. No.", TEXT),
        ("FED Amount", MONEY),
        ("SRO No./Schedule No.", TEXT),
        ("Item Sr. No.", TEXT),
        ("Total Value of Sales (In case of PAID only)", MONEY),
    ),
}
WIDTHS = {DATE: 110, COUNT: 110, NUMBER: 110, MONEY: 140, TEXT: 150}
ROW_NUMBERS, WIDTH_OF_ROW_NUMBER = ("S. No.", "Sr", "Ref."), 95
MAX_WIDTH, MAX_WIDTH_OF_DESCRIPTION = 420, 680


def get_annex_columns(names, rows=()):
    """The columns of a report. `names`: what is in COLUMNS for the annex"""
    columns = []
    for number, (label, fieldtype) in enumerate(names, 1):
        options = "Company:company:default_currency" if fieldtype == MONEY else None
        values = {"disable_total": 1} if fieldtype == NUMBER else {}
        # The names are long, and the number is how the SRO refers to a column.
        width = min(max(WIDTHS[fieldtype], 9 * len(label) + 40), MAX_WIDTH)
        if label.startswith(ROW_NUMBERS):
            width = WIDTH_OF_ROW_NUMBER
        elif fieldtype == TEXT and rows:
            # As wide as the texts in it. Some descriptions are whole sentences.
            longest = max(len(cstr(row.get(f"column_{number}"))) for row in rows)
            most = MAX_WIDTH_OF_DESCRIPTION if "Description" in label else MAX_WIDTH
            width = min(max(width, 8 * longest + 10), most)
        columns.append(
            get_report_column(
                f"{number}. {label}",
                f"column_{number}",
                width,
                fieldtype=fieldtype,
                options=options,
                **values,
            )
        )
    return columns


def get_line(names, company, values):
    """`values`: {name of the column: value}. Whatever is not in it stays empty."""
    line = {"company": company}
    for number, (label, _fieldtype) in enumerate(names, 1):
        line[f"column_{number}"] = values.get(label)
    return line


def _get_company(company):
    row = frappe.get_cached_value(
        "Company", company, ["company_name", "tax_id", "custom_province"], as_dict=True
    )
    return row.company_name, normalise_tax_id(row.tax_id), normalise_province(row.custom_province)


def get_annex_c(company, rows):
    """`rows`: those of the FBR Sales Tax Report."""
    seller, tax_id, province = _get_company(company)
    # Exports are in Annex-D, and services in the return of the province.
    rows = [row for row in rows if not row.service_tax and not (row.abroad and not row.sales_tax)]
    advances = _get_advances({row.name for row in rows if row.doctype == "Sales Invoice"})
    lines = []
    for number, row in enumerate(rows, 1):
        in_mode = get_in_sales_tax_mode(row.sale_type, row.fed)
        values = {
            "Fixed Assets/Capital Goods": "Yes" if row.is_fixed_asset else "No",
            "Sr. No.": str(number),
            "Buyer Registration No": row.buyer_tax_id,
            "Buyer Name": row.customer_name,
            "Buyer Type": row.registration,
            "Supplier Registration No.": tax_id,
            "Supplier Name": seller,
            "Sale Origination Province": row.seller_province or province,
            "Destination Province": row.province,
            "Sale Type": row.sale_type,
            "Invoice Type": row.kind,
            "Invoice No.": row.fbr_invoice_number or row.name,
            "Invoice Date": row.posting_date,
            "Product Description": row.item_name,
            "HS Code": row.hs_code,
            "Rate": row.rate_text or format_rate(row.rate),
            "Quantity": row.qty,
            "UoM": map_uom(row.uom),
            "Fixed/notified value or Retail Price/Toll Charges": row.retail_value,
            "Value of Sales Excl. ST": row.value,
            "Sales Tax/FED in ST Mode": flt(row.sales_tax + in_mode, 2),
            "ST Withheld at Source": row.sales_tax_withheld,
            "Extra Tax": row.extra_tax,
            "Further Tax": row.further_tax,
            "APR Ref. No.": advances.get((row.name, row.item_code)),
            "FED Amount": flt(row.fed - in_mode, 2),
            "SRO No./Schedule No.": row.sro_schedule_no,
            "Item Sr. No.": row.sro_item_serial_no,
        }
        lines.append(get_line(COLUMNS[ANNEX_C], company, values))
    return lines


def _get_advances(names):
    """{(invoice, item): the numbers of the advance receipt invoices that it takes off}"""
    advances = {}
    for batch in create_batch(sorted(names), BATCH_SIZE):
        found = get_children(
            "Sales Invoice",
            "custom_fbr_advances",
            batch,
            ("item_code", "advance_invoice", "fbr_invoice_number"),
        )
        for name, rows in found.items():
            for row in rows:
                numbers = advances.setdefault((name, row.item_code), [])
                numbers.append(row.fbr_invoice_number or row.advance_invoice)
    return {key: ", ".join(numbers) for key, numbers in advances.items()}


def get_annex_a(company, invoices, claims_service_tax=False):
    """`invoices`: from `fbr_purchase.get_purchases`."""
    buyer, tax_id, province = _get_company(company)
    # What is imported is in Annex-B.
    invoices = [invoice for invoice in invoices if not invoice.imported]
    provinces = _get_provinces({invoice.supplier for invoice in invoices})
    lines = []
    for batch in create_batch(invoices, BATCH_SIZE):
        items = get_purchased_items([invoice.name for invoice in batch])
        for invoice in batch:
            rows = [
                row
                for row in items[invoice.name]
                if claims_service_tax or row.sales_tax or not row.service_tax
            ]
            withheld = _split(invoice.sales_tax_withheld, [flt(row.base_net_amount) for row in rows])
            refused = invoice[MATCH_FIELD] in (NOT_IN_LIST, CANCELLED) or (
                invoice.taxpayer_status == NOT_REGISTERED
            )
            for row, kept_back in zip(rows, withheld, strict=True):
                item = _get_item(row.item_code)
                in_mode = get_in_sales_tax_mode(item.custom_sale_type, row.fed)
                tax = flt(row.sales_tax + in_mode + row.service_tax, 2)
                values = {
                    "Sr. No.": str(len(lines) + 1),
                    "Fixed Assets/Capital Goods": "Yes" if cint(row.is_fixed_asset) else "No",
                    "InAdmissible Creditable inputs": "Yes" if refused and tax else "No",
                    "Reason for Non Creditable Input": " ".join(invoice.problems) if refused else "",
                    "Supplier Registration No.": invoice.tax_id,
                    "Supplier Name": invoice.supplier_name,
                    "Supplier Type": get_supplier_type(invoice, tax),
                    "Buyer Registration No.": tax_id,
                    "Buyer Name": buyer,
                    "Sales Origination Province": provinces.get(invoice.supplier),
                    "Destination of Supply Province": province,
                    "Document Type": "Debit Note" if cint(invoice.is_return) else "Purchase Invoice",
                    "Document Number": invoice.fbr_invoice_number or invoice.bill_no or invoice.name,
                    "Document Date": invoice.bill_date or invoice.posting_date,
                    "Purchase Type": item.custom_sale_type,
                    "Product Description": row.item_name or row.item_code,
                    "HS Code": item.custom_hs_code,
                    "Rate": format_rate(row.rate),
                    "UoM": map_uom(row.uom),
                    "Quantity/Electricity Units": row.qty,
                    "Values of Purchases Excl. Sales Tax": row.base_net_amount,
                    "Sales Tax/FED in ST Mode": tax,
                    "Sales Tax Claimed in": formatdate(invoice.posting_date, "MMMM yyyy"),
                    "ST Withheld as WH Agent": kept_back,
                    "Extra Tax": row.extra_tax,
                    "Further Tax": row.further_tax,
                    "Input Credit not Allowed": tax if refused else 0.0,
                    "FED Amount": flt(row.fed - in_mode, 2),
                    "SRO No./Schedule No.": item.custom_fbr_sro_schedule_no,
                    "Item Sr. No.": item.custom_fbr_sro_item_serial_no,
                }
                lines.append(get_line(COLUMNS[ANNEX_A], company, values))
    return lines


def get_supplier_type(invoice, tax):
    """Only who is registered can charge sales tax."""
    if invoice.taxpayer_status == NOT_REGISTERED:
        return "Unregistered"
    return "Registered" if tax or invoice.taxpayer_status in (ACTIVE, INACTIVE) else "Unregistered"


def _get_provinces(suppliers):
    """As far as their addresses name one."""
    rows = frappe.get_all(
        "Supplier",
        filters={"name": ["in", list(suppliers)], "supplier_primary_address": ["is", "set"]},
        fields=["name", "supplier_primary_address"],
    )
    addresses = [row.supplier_primary_address for row in rows]
    found = frappe.get_all("Address", filters={"name": ["in", addresses]}, fields=["name", "state"])
    states = {row.name: normalise_province(row.state) for row in found}
    return {row.name: states.get(row.supplier_primary_address) for row in rows}


def _get_item(item_code):
    fields = ["custom_hs_code", "custom_sale_type", *RATE_FIELDS]
    return (
        item_code and frappe.get_cached_value("Item", item_code, fields, as_dict=True)
    ) or frappe._dict.fromkeys(fields, "")


def _split(amount, values):
    """An amount of the whole invoice, divided among its lines."""
    total, left, parts = sum(values), flt(amount, 2), []
    for value in values[:-1]:
        parts.append(flt(amount * value / total, 2) if total else 0.0)
        left = flt(left - parts[-1], 2)
    return [*parts, left] if values else []
