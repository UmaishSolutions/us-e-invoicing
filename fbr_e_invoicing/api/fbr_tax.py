"""Split the taxes charged on an invoice into the tax buckets FBR asks for."""

import json
import re
from collections import defaultdict

import frappe
from frappe.utils import cstr, flt

SALES_TAX = "Sales Tax"
FURTHER_TAX = "Further Tax"
EXTRA_TAX = "Extra Tax"
FED = "FED"
SALES_TAX_WITHHELD = "Sales Tax Withheld"
NOT_REPORTED = "Not Reported"


def classify_tax_account(account):
    """FBR bucket of an Account: explicit `custom_fbr_tax_type`, else by its name."""
    if not account:
        return NOT_REPORTED

    fields = ["account_name", "account_type"]
    if frappe.db.has_column("Account", "custom_fbr_tax_type"):
        fields.append("custom_fbr_tax_type")
    row = frappe.db.get_value("Account", account, fields, as_dict=True) or frappe._dict()
    if row.get("custom_fbr_tax_type"):
        return row.custom_fbr_tax_type

    name = cstr(row.get("account_name") or account).casefold()
    if re.search(r"\b23[67][a-z]?\b|income tax|\bwht\b", name):
        return NOT_REPORTED
    if "further" in name:
        return FURTHER_TAX
    if "extra tax" in name:
        return EXTRA_TAX
    if re.search(r"\bfed\b|excise", name):
        return FED
    if "withheld" in name:
        return SALES_TAX_WITHHELD
    if "withholding" in name or "input" in name or "purchase" in name:
        return NOT_REPORTED
    if row.get("account_type") == "Tax" or re.search(r"sales tax|\bgst\b", name):
        return SALES_TAX
    return NOT_REPORTED


def _parse_item_tax_rate(value):
    if isinstance(value, str):
        try:
            value = json.loads(value or "{}")
        except ValueError:
            value = {}
    return value or {}


def _iter_native_details(doc):
    """(item row name, tax row name, rate, amount) from ERPNext's own per-item split."""
    unsaved = doc.get("_item_wise_tax_details")
    if unsaved:
        for row in unsaved:
            if row.get("item") and row.get("tax"):
                yield row["item"].name, row["tax"].name, flt(row.get("rate")), flt(row.get("amount"))
        return
    for row in doc.get("item_wise_tax_details") or []:
        yield row.item_row, row.tax_row, flt(row.rate), flt(row.amount)


def _iter_computed_details(doc):
    """Same tuples for ERPNext versions (or old invoices) without a per-item split."""
    items = doc.get("items") or []
    total_net = sum(flt(item.base_net_amount) for item in items)
    for tax in doc.get("taxes") or []:
        total = flt(tax.base_tax_amount_after_discount_amount) or flt(tax.base_tax_amount)
        for item in items:
            net = flt(item.base_net_amount)
            if tax.charge_type == "On Net Total":
                rate = flt(_parse_item_tax_rate(item.item_tax_rate).get(tax.account_head, tax.rate))
                yield item.name, tax.name, rate, net * rate / 100.0
            else:
                yield item.name, tax.name, 0.0, (total * net / total_net) if total_net else 0.0


def get_item_taxes(doc):
    """{item row name: {"amounts": {bucket: amount}, "rates": {bucket: rate}}}.

    Amounts are positive and in company currency.
    """
    result = {
        item.name: {"amounts": defaultdict(float), "rates": defaultdict(float)}
        for item in doc.get("items") or []
    }
    taxes = {tax.name: tax for tax in doc.get("taxes") or []}
    buckets = {name: classify_tax_account(tax.account_head) for name, tax in taxes.items()}

    details = [row for row in _iter_native_details(doc) if row[0] in result and row[1] in taxes]
    if not details:
        details = list(_iter_computed_details(doc))

    for item_name, tax_name, rate, amount in details:
        entry = result[item_name]
        entry["amounts"][buckets[tax_name]] += amount
        if taxes[tax_name].charge_type == "On Net Total":
            entry["rates"][buckets[tax_name]] += rate

    for entry in result.values():
        for bucket in entry["amounts"]:
            entry["amounts"][bucket] = flt(abs(entry["amounts"][bucket]), 2)
    return result


def has_sales_tax_row(doc):
    return any(
        classify_tax_account(tax.account_head) == SALES_TAX for tax in doc.get("taxes") or []
    )
