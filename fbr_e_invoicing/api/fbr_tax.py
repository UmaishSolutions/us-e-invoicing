"""Split the taxes charged on an invoice into the tax buckets FBR asks for."""

import json
import re
from collections import defaultdict

import frappe
from frappe.utils import cint, cstr, flt

from fbr_e_invoicing.api.fbr_advance import get_advance_share
from fbr_e_invoicing.api.fbr_retail_price import (
    ON_NET_TOTAL,
    ON_RETAIL_PRICE,
    get_retail_value,
    get_row_price,
)

SALES_TAX = "Sales Tax"
FURTHER_TAX = "Further Tax"
EXTRA_TAX = "Extra Tax"
FED = "FED"
SALES_TAX_WITHHELD = "Sales Tax Withheld"
NOT_REPORTED = "Not Reported"
# Of a province, which has a return of its own.
SERVICE_TAX = "Sales Tax on Services"
# What integrated retailers collect with each invoice, SRO 1006(I)/2021. It is no tax, and has a row of its
# own on the return.
POS_FEE = "POS Service Fee"
# So do the levies on petroleum products, and on vehicles with an engine. The names they are known by:
PETROLEUM_LEVY = "Petroleum Levy"
CLIMATE_LEVY = "Climate Support Levy"
NEV_LEVY = "NEV Adoption Levy"
LEVIES = {
    PETROLEUM_LEVY: r"petroleum\b.*\blevy\b|\bpdl\b",
    CLIMATE_LEVY: r"climate\b.*\blevy\b|\bcarbon levy\b|\bcsl\b",
    NEV_LEVY: r"(\bnev\b|new energy vehicle).*\blevy\b",
}
# These can be on an invoice as well, but not among the taxes that FBR's interface asks for.
NO_SALES_TAX = (NOT_REPORTED, SALES_TAX_WITHHELD, POS_FEE, *LEVIES)
ON_TOTAL_SO_FAR = "On Previous Row Total"


def classify_tax_account(account):
    """FBR bucket of an Account. FBR's interface has one field for the sales tax on goods and that on
    services, so they are the same here."""
    bucket = classify_output_tax(account)
    if bucket == POS_FEE or bucket in LEVIES:
        return NOT_REPORTED
    return SALES_TAX if bucket == SERVICE_TAX else bucket


def classify_output_tax(account):
    """The same, but with the sales tax of the provinces, the POS service fee and the levies apart. What
    was chosen as `FBR Tax Type` counts, otherwise the name decides."""
    row = get_account(account)
    return row.custom_fbr_tax_type or get_bucket_by_name(row.account_name, row.account_type, on_sales=True)


def get_account(account):
    """What the tax accounts are told apart by. The name is there in any case."""
    fields = ["account_name", "account_type", "root_type", "custom_fbr_tax_type"]
    row = (account and frappe.get_cached_value("Account", account, fields, as_dict=True)) or frappe._dict()
    row.account_name = cstr(row.account_name or account)
    return row


def is_provincial(account_name):
    """Services are taxed by the provinces, but in Islamabad by FBR: section 3 of the Islamabad Capital
    Territory (Tax on Services) Ordinance, 2001."""
    name = cstr(account_name).casefold()
    if re.search(r"islamabad|capital territory|\bict\b", name):
        return False
    return "service" in name or bool(re.search(r"\b(srb|sst|pra|pst|kpra|bra)\b", name))


def get_bucket_by_name(name, account_type, on_sales=False):
    name = cstr(name).casefold()
    if re.search(r"\b23[67][a-z]?\b|income tax|\bwht\b", name):
        return NOT_REPORTED
    if re.search(r"\b(pos|fbr)\b.*\bfee\b", name):
        return POS_FEE if on_sales else NOT_REPORTED
    if "further" in name:
        return FURTHER_TAX
    if "extra tax" in name:
        return EXTRA_TAX
    if re.search(r"\bfed\b|excise", name):
        return FED
    if "withheld" in name:
        return SALES_TAX_WITHHELD
    if "withholding" in name or (on_sales and ("input" in name or "purchase" in name)):
        return NOT_REPORTED
    is_sales_tax = re.search(r"sales tax|\bgst\b", name)
    if not is_sales_tax:
        for levy, pattern in LEVIES.items():
            if re.search(pattern, name):
                return levy if on_sales else NOT_REPORTED
        # Often of the type Tax, like whatever is in the taxes of a document, also at the customs.
        if re.search(r"\bduty\b|\bcess\b|\blevy\b|\badvance tax\b", name):
            return NOT_REPORTED
    if is_sales_tax or account_type == "Tax":
        return SERVICE_TAX if is_provincial(name) else SALES_TAX
    return NOT_REPORTED


def _parse_item_tax_rate(value):
    if isinstance(value, str):
        try:
            value = json.loads(value or "{}")
        except ValueError:
            value = {}
    return value or {}


def name_rows(doc):
    """Taxes are found by the names of the rows. ERPNext and API clients add rows without one, which
    they otherwise only get when they are saved."""
    for row in [*(doc.get("items") or []), *(doc.get("taxes") or [])]:
        if not row.name:
            row.name = frappe.generate_hash(length=10)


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


def _iter_computed_details(doc, taxes):
    """The same tuples for taxes without a split by item: in old invoices, and for amounts merged
    from delivery notes, whose split ERPNext forgets when the invoice is saved again."""
    items = doc.get("items") or []
    total_net = sum(flt(item.base_net_amount) for item in items)
    for tax in taxes:
        total = flt(tax.base_tax_amount_after_discount_amount) or flt(tax.base_tax_amount)
        split = None if tax.charge_type == ON_NET_TOTAL else _split_by_rates(items, tax, total)
        for item in items:
            net = flt(item.base_net_amount)
            if tax.charge_type == ON_NET_TOTAL:
                rate = flt(_parse_item_tax_rate(item.item_tax_rate).get(tax.account_head, tax.rate))
                yield item.name, tax.name, rate, net * rate / 100.0
            elif split:
                yield item.name, tax.name, *split[item.name]
            else:
                # Nobody knows the rate, which is not the same as 0%.
                yield item.name, tax.name, None, (total * net / total_net) if total_net else 0.0


def _split_by_rates(items, tax, total):
    """{item row name: (rate, amount)} if the rates of the items' own tax templates explain the total."""
    split = {}
    for item in items:
        rate = _parse_item_tax_rate(item.item_tax_rate).get(tax.account_head)
        if rate is None:
            return None
        base = flt(item.base_net_amount)
        if classify_tax_account(tax.account_head) == SALES_TAX and flt(item.get("custom_fbr_retail_price")):
            base = get_retail_value(item, get_row_price(item))
        split[item.name] = (flt(rate), base * flt(rate) / 100.0)
    explained = sum(amount for _rate, amount in split.values())
    return split if total and abs(explained - total) <= 1 + 0.01 * len(items) else None


def iter_tax_details(doc):
    """(item row name, tax row name, rate, amount) with amounts in company currency.

    Rows that take off advance receipt invoices are left out. The rate is None if it is not known.
    """
    name_rows(doc)
    items = {item.name for item in doc.get("items") or []}
    taxes = {tax.name: tax for tax in doc.get("taxes") or [] if not cint(tax.get("custom_fbr_advance_row"))}
    native = [row for row in _iter_native_details(doc) if row[0] in items and row[1] in taxes]
    found = {row[1] for row in native}
    return native + list(
        _iter_computed_details(
            doc,
            [
                tax
                for name, tax in taxes.items()
                if name not in found and (not native or flt(tax.base_tax_amount))
            ],
        )
    )


def _is_rate_of_goods(tax):
    """Not that of a tax on another tax. Taxes merged from several delivery notes are fixed
    amounts, but ERPNext still knows their rates. Sales tax is due on the value with excise duty,
    section 2(46) of the Sales Tax Act, so it stays a rate if it is charged on the total so far."""
    return (
        tax.charge_type in (ON_NET_TOTAL, ON_RETAIL_PRICE)
        or cint(tax.get("dont_recompute_tax"))
        or (tax.charge_type == ON_TOTAL_SO_FAR and classify_tax_account(tax.account_head) == SALES_TAX)
    )


def get_item_taxes(doc, classify=classify_tax_account):
    """{item row name: {"amounts": {bucket: amount}, "rates": {bucket: rate}}}.

    Amounts are positive, in company currency and without the part that was already
    invoiced on advance receipt invoices.
    """
    name_rows(doc)
    result = {
        item.name: {"amounts": defaultdict(float), "rates": defaultdict(float)}
        for item in doc.get("items") or []
    }
    taxes = {tax.name: tax for tax in doc.get("taxes") or []}
    buckets = {name: classify(tax.account_head) for name, tax in taxes.items()}

    for item_name, tax_name, rate, amount in iter_tax_details(doc):
        entry = result[item_name]
        entry["amounts"][buckets[tax_name]] += amount
        if rate is not None and _is_rate_of_goods(taxes[tax_name]):
            entry["rates"][buckets[tax_name]] += rate

    for item in doc.get("items") or []:
        amounts, left = result[item.name]["amounts"], 1 - get_advance_share(item)
        for bucket in amounts:
            amounts[bucket] = flt(abs(amounts[bucket]) * left, 2)
    return result


def get_charged_taxes(doc):
    """{item row name: (rate, amount)} of the taxes FBR gets to see, in the currency of the invoice."""
    name_rows(doc)
    taxes = {
        tax.name: tax
        for tax in doc.get("taxes") or []
        if classify_tax_account(tax.account_head) not in NO_SALES_TAX
    }
    rates, amounts = defaultdict(float), defaultdict(float)
    for item_name, tax_name, rate, amount in iter_tax_details(doc):
        if tax_name in taxes:
            amounts[item_name] += amount
            if rate is not None and _is_rate_of_goods(taxes[tax_name]):
                rates[item_name] += rate
    exchange_rate = flt(doc.get("conversion_rate")) or 1
    return {
        item.name: (flt(rates[item.name], 4), flt(amounts[item.name] / exchange_rate, 2))
        for item in doc.get("items") or []
    }


def get_template_rates(item_tax_template, classify=classify_tax_account):
    """{bucket: rate} of an Item Tax Template."""
    rates = defaultdict(float)
    if item_tax_template and frappe.db.exists("Item Tax Template", item_tax_template, cache=True):
        for row in frappe.get_cached_doc("Item Tax Template", item_tax_template).taxes:
            rates[classify(row.tax_type)] += flt(row.tax_rate)
    return rates


def has_sales_tax_row(doc):
    return any(
        classify_tax_account(tax.account_head) == SALES_TAX
        for tax in doc.get("taxes") or []
        if not cint(tax.get("custom_fbr_advance_row"))
    )
