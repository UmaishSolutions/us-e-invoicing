"""Purchases: the input tax that a Company claims back in its sales tax return.

A claim only counts if the supplier has declared the same invoice. FBR matches the two, and since
the Finance Act, 2026 what its system cannot match costs a penalty of 20% on top of the tax (section
33, serial 30 of the Sales Tax Act). So what is missing has to be found before the return is filed.

Nothing here stops a purchase from being entered: these are hints.
"""

import re
from collections import defaultdict

import frappe
from frappe import _
from frappe.query_builder.functions import Max, Sum
from frappe.utils import (
    add_days,
    cint,
    create_batch,
    cstr,
    escape_html,
    flt,
    get_first_day,
    get_last_day,
    getdate,
    nowdate,
)

from fbr_e_invoicing.api.fbr_reference import BUYER_TAX_ID_LENGTHS, normalise_tax_id
from fbr_e_invoicing.api.fbr_status import FBR_NUMBER
from fbr_e_invoicing.api.fbr_tax import (
    EXTRA_TAX,
    FED,
    FURTHER_TAX,
    NO_SALES_TAX,
    SALES_TAX,
    SERVICE_TAX,
    get_account,
    get_bucket_by_name,
    iter_tax_details,
)
from fbr_e_invoicing.api.fbr_taxpayer import INACTIVE, NOT_REGISTERED, PARTY_FIELDS
from fbr_e_invoicing.api.fbr_withheld_sales_tax import get_missing, get_withheld, is_inactive, is_used
from fbr_e_invoicing.utils import get_children, is_fbr_enabled

NUMBER_FIELD = "custom_fbr_invoice_number"
MATCH_FIELD = "custom_fbr_match"
# Results of an FBR Comparison
MATCHES, NOT_IN_LIST, CANCELLED, AMOUNT_DIFFERS = (
    "Matches",
    "Not in FBR's List",
    "Cancelled at FBR",
    "Amount Differs",
)
# The number anywhere in what a scanner has read, for example in a web address.
NUMBER_IN_TEXT = re.compile(r"(?:\d{13}|[0-9A-Z]{7})DI\d{13}")
# "DI" and the time in milliseconds follow the tax number of the seller.
SUFFIX_LENGTH = 15

TAX_FIELDS = {
    SALES_TAX: "sales_tax",
    SERVICE_TAX: "service_tax",
    FURTHER_TAX: "further_tax",
    EXTRA_TAX: "extra_tax",
    FED: "fed",
}
# The category of a tax that the supplier is paid, but that belongs to the value of the goods.
VALUED = "Valuation and Total"
# The Type of a tax whose rate is an amount, not a percentage.
PER_UNIT = "On Item Quantity"
CHILD_FIELDS = {
    "items": (
        "item_code",
        "item_name",
        "description",
        "qty",
        "uom",
        "conversion_factor",
        "base_net_amount",
        "item_tax_rate",
        "is_fixed_asset",
        "purchase_invoice_item",
        "custom_fbr_purchase_type",
        "custom_fbr_sro_schedule_no",
        "custom_fbr_sro_item_serial_no",
    ),
    "taxes": (
        "category",
        "add_deduct_tax",
        "charge_type",
        "account_head",
        "rate",
        "base_tax_amount",
        "base_tax_amount_after_discount_amount",
        "dont_recompute_tax",
    ),
    "item_wise_tax_details": ("item_row", "tax_row", "rate", "amount"),
}
# Section 7(1): in the return of the same tax period or of one of the six after it.
CLAIM_PERIODS = 6
# Section 73: what is bought from one supplier in a tax period, if it is more than this, has to be
# paid through a bank within 180 days.
BANK_LIMIT = 50_000
PAYMENT_DAYS = 180
BATCH_SIZE = 500


# ============================================================
# THE SUPPLIER'S FBR INVOICE NUMBER
# ============================================================


def read_invoice_number(text):
    """The number in what was typed or scanned. Those of FBR's older POS system look different and
    stay as they are."""
    text = cstr(text).strip()
    match = NUMBER_IN_TEXT.search(text.upper())
    return match.group() if match else text


def get_seller(number):
    """The NTN or CNIC of the seller, which every number of FBR's digital invoicing starts with."""
    return cstr(number)[:-SUFFIX_LENGTH] if FBR_NUMBER.fullmatch(cstr(number)) else ""


def check_supplier_invoice(doc, method=None):
    """`validate` and `before_update_after_submit` of Purchase Invoice."""
    doc.set(NUMBER_FIELD, read_invoice_number(doc.get(NUMBER_FIELD)) or None)
    before = doc.get_doc_before_save()
    if before and all(before.get(field) == doc.get(field) for field in (NUMBER_FIELD, "supplier")):
        return
    # The last comparison was about another number.
    doc.set(MATCH_FIELD, None)
    if not doc.get(NUMBER_FIELD) or not is_fbr_enabled(doc.company):
        return
    duplicates = frappe.get_all(
        "Purchase Invoice",
        filters={NUMBER_FIELD: doc.get(NUMBER_FIELD), "docstatus": ["<", 2], "name": ["!=", doc.name or ""]},
        order_by="name",
        limit=5,
        pluck="name",
    )
    problems = get_number_problems(
        doc.get(NUMBER_FIELD),
        frappe.db.get_value("Supplier", doc.supplier, ["tax_id", "custom_cnic"]) or (),
        frappe.db.get_value("Company", doc.company, "tax_id"),
        duplicates,
    )
    if problems:
        frappe.msgprint(
            "<br>".join(escape_html(problem) for problem in problems), indicator="orange", alert=True
        )


def get_number_problems(number, supplier_tax_ids, company_tax_id, duplicates=()):
    """`supplier_tax_ids`: the Tax ID and the CNIC of the supplier, as far as they are known."""
    problems = []
    seller = get_seller(number)
    # Somebody may be registered with a CNIC and only be known here by an NTN. That proves nothing.
    known = [normalise_tax_id(tax_id) for tax_id in supplier_tax_ids]
    known = [tax_id for tax_id in known if len(tax_id) == len(seller)]
    if seller and seller == normalise_tax_id(company_tax_id):
        problems.append(_("The FBR Invoice Number is one of your own Company."))
    elif seller and known and seller not in known:
        problems.append(
            _("The FBR Invoice Number belongs to the NTN or CNIC {0}, but the supplier has {1}.").format(
                seller, known[0]
            )
        )
    if duplicates:
        problems.append(_("The FBR Invoice Number is on {0} as well.").format(", ".join(duplicates)))
    return problems


# ============================================================
# INPUT TAX
# ============================================================


def classify_input_tax(account):
    """What a tax on a purchase is, or None if it cannot be claimed or is no sales tax."""
    row = get_account(account)
    bucket = row.custom_fbr_tax_type
    # Tax that is booked as a cost is not claimed.
    if not bucket and row.root_type != "Expense":
        bucket = get_bucket_by_name(row.account_name, row.account_type)
    return bucket if bucket and bucket not in NO_SALES_TAX else None


def is_unknown_input_tax(account):
    """Whether an account is left out only because nothing says that it is a tax."""
    row = get_account(account)
    if row.custom_fbr_tax_type or row.root_type == "Expense" or classify_input_tax(account):
        return False
    return get_bucket_by_name(row.account_name, "Tax") not in NO_SALES_TAX


def get_purchases(company, from_date, to_date, supplier=None, ignore_permissions=False):
    """The submitted Purchase Invoices of a period with their taxes, and in `problems` what stands
    in the way of claiming them. In company currency, and those that the current user may read.
    `ignore_permissions`: for sums of the whole Company, such as those of a tax return."""
    filters = {
        "company": company,
        "docstatus": 1,
        "is_opening": ["!=", "Yes"],
        "posting_date": ["between", [from_date, to_date]],
    }
    if supplier:
        filters["supplier"] = supplier
    rows = frappe.get_list(
        "Purchase Invoice",
        filters=filters,
        fields=[
            "name",
            "company",
            "posting_date",
            "supplier",
            "supplier_name",
            "bill_no",
            "bill_date",
            "is_return",
            "is_paid",
            "cash_bank_account",
            "base_net_total",
            "base_grand_total",
            "outstanding_amount",
            NUMBER_FIELD,
            MATCH_FIELD,
        ],
        order_by="posting_date asc, name asc",
        ignore_permissions=ignore_permissions,
    )
    suppliers = _get_suppliers({row.supplier for row in rows})
    taxes, in_cash, last_payments, withheld, missing = {}, set(), {}, {}, {}
    inactive = {name for name, party in suppliers.items() if is_inactive(party)}
    for batch in create_batch([row.name for row in rows if row.supplier in inactive], BATCH_SIZE):
        missing.update(get_missing(batch))
    for batch in create_batch([row.name for row in rows], BATCH_SIZE):
        withheld.update(get_withheld(batch))
        taxes.update(get_input_taxes(batch))
        in_cash.update(_get_paid_in_cash(batch))
        last_payments.update(_get_last_payments(batch))
    bought, numbers = _get_bought(company, from_date, to_date, list(suppliers)), defaultdict(list)
    for row in _get_same_numbers({row[NUMBER_FIELD] for row in rows if row[NUMBER_FIELD]}):
        numbers[row[NUMBER_FIELD]].append(row.name)
    company_tax_id = frappe.get_cached_value("Company", company, "tax_id")
    withholds = is_used(company)

    for row in rows:
        row.update(dict.fromkeys(TAX_FIELDS.values(), 0.0))
        row.update(taxes.get(row.name) or {})
        found = suppliers.get(row.supplier) or frappe._dict()
        row.tax_id = normalise_tax_id(found.tax_id or found.custom_cnic)
        row.taxpayer_status = found.custom_fbr_taxpayer_status
        row.filer_status = found.custom_fbr_filer_status
        row.imported = found.country not in (None, "", "Pakistan")
        row.input_tax = flt(row.sales_tax + row.service_tax, 2)
        # Paid to FBR with the return, or to a province.
        kept_back = withheld.get(row.name) or {}
        row.sales_tax_withheld = flt(kept_back.get(SALES_TAX), 2)
        row.service_tax_withheld = flt(kept_back.get(SERVICE_TAX), 2)
        row.not_withheld = missing.get(row.name) or 0.0
        row.fbr_invoice_number = row[NUMBER_FIELD]
        row.problems = []
        if row.input_tax and not cint(row.is_return):
            others = [name for name in numbers[row.fbr_invoice_number] if name != row.name]
            row.problems = [
                *_get_invoice_problems(row),
                *get_number_problems(
                    row.fbr_invoice_number, [found.tax_id, found.custom_cnic], company_tax_id, others
                ),
                *_get_payment_problems(
                    row, bought[_get_period_key(row)], row.name in in_cash, last_payments.get(row.name)
                ),
            ]
        if withholds and row.not_withheld:
            row.problems.append(
                _("Sales tax of {0} was not withheld, but the supplier is not an active taxpayer.").format(
                    f"{row.not_withheld:,.2f}"
                )
            )
    return rows


def _get_bought(company, from_date, to_date, suppliers):
    """{(supplier, year, month): value with taxes} in whole months. What was withheld is part of it."""
    bought = defaultdict(float)
    for suppliers_batch in create_batch(suppliers, BATCH_SIZE):
        rows = frappe.get_all(
            "Purchase Invoice",
            filters={
                "company": company,
                "docstatus": 1,
                "is_opening": ["!=", "Yes"],
                "posting_date": ["between", [get_first_day(from_date), get_last_day(to_date)]],
                "supplier": ["in", suppliers_batch],
            },
            fields=["name", "supplier", "posting_date", "base_net_total"],
        )
        for batch in create_batch(rows, BATCH_SIZE):
            taxes = get_input_taxes([row.name for row in batch])
            for row in batch:
                bought[_get_period_key(row)] += flt(row.base_net_total) + sum(
                    (taxes.get(row.name) or {}).values()
                )
    return bought


def _get_period_key(row):
    date = getdate(row.posting_date)
    return row.supplier, date.year, date.month


def _get_suppliers(names):
    return {
        row.name: row
        for row in frappe.get_all(
            "Supplier",
            filters={"name": ["in", list(names)]},
            fields=PARTY_FIELDS["Supplier"],
        )
    }


def _get_same_numbers(numbers):
    return frappe.get_all(
        "Purchase Invoice",
        filters={NUMBER_FIELD: ["in", list(numbers)], "docstatus": ["<", 2]},
        fields=["name", NUMBER_FIELD],
        order_by="name",
    )


def get_input_taxes(names):
    """{invoice: {field: amount}}. What is added to the value of goods, or deducted, is no input tax."""
    tax = frappe.qb.DocType("Purchase Taxes and Charges")
    taxes, in_valuation = defaultdict(lambda: defaultdict(float)), set()
    for name, account, category, amount in (
        frappe.qb.from_(tax)
        .select(tax.parent, tax.account_head, tax.category, Sum(tax.base_tax_amount_after_discount_amount))
        .where((tax.parenttype == "Purchase Invoice") & tax.parent.isin(names))
        .where((tax.category != "Valuation") & (tax.add_deduct_tax != "Deduct"))
        .groupby(tax.parent, tax.account_head, tax.category)
    ).run():
        if fieldname := TAX_FIELDS.get(classify_input_tax(account)):
            taxes[name][fieldname] = flt(taxes[name][fieldname] + flt(amount), 2)
            if category == VALUED:
                in_valuation.add(name)
    if in_valuation:
        for name, rows in get_purchased_items(list(in_valuation)).items():
            taxes[name] = {field: flt(sum(row[field] for row in rows), 2) for field in TAX_FIELDS.values()}
    return taxes


def get_purchased_items(names):
    """{invoice: rows} of these Purchase Invoices, each with the input tax on it, in company currency."""
    children = {
        fieldname: get_children("Purchase Invoice", fieldname, names, CHILD_FIELDS[fieldname])
        for fieldname in CHILD_FIELDS
    }
    result = {}
    for name in names:
        doc = frappe._dict({fieldname: rows[name] for fieldname, rows in children.items()})
        items = {item.name: item for item in doc["items"]}
        accounts, per_unit = {}, {tax.name for tax in doc.taxes if tax.charge_type == PER_UNIT}
        for tax in doc.taxes:
            if tax.category != "Valuation" and tax.add_deduct_tax != "Deduct":
                accounts[tax.name] = (TAX_FIELDS.get(classify_input_tax(tax.account_head)), tax.category)
        for item in items.values():
            item.update(dict.fromkeys(TAX_FIELDS.values(), 0.0), rate=0.0)
        for item_name, tax_name, rate, amount in iter_tax_details(doc):
            fieldname, category = accounts.get(tax_name) or (None, None)
            item = items[item_name]
            # ERPNext takes this back from the tax account and adds it to the value of the goods.
            if not fieldname or (category == VALUED and _is_valued(item)):
                continue
            item[fieldname] += flt(amount)
            if TAX_FIELDS[SALES_TAX] == fieldname and tax_name not in per_unit:
                item.rate += flt(rate)
        for item in items.values():
            item.update({field: flt(item[field], 2) for field in TAX_FIELDS.values()})
        result[name] = doc["items"]
    return result


def _is_valued(item):
    return cint(item.is_fixed_asset) or cint(
        item.item_code and frappe.get_cached_value("Item", item.item_code, "is_stock_item")
    )


def _get_paid_in_cash(names):
    """Those of these invoices that were paid from a cash account, at least in part."""
    paid = {
        row.name
        for row in frappe.get_all(
            "Purchase Invoice",
            filters={"name": ["in", names], "is_paid": 1},
            fields=["name", "cash_bank_account"],
        )
        if row.cash_bank_account
        and frappe.get_cached_value("Account", row.cash_bank_account, "account_type") == "Cash"
    }
    payment, reference = frappe.qb.DocType("Payment Entry"), frappe.qb.DocType("Payment Entry Reference")
    rows = (
        frappe.qb.from_(reference)
        .inner_join(payment)
        .on(payment.name == reference.parent)
        .select(reference.reference_name)
        .where((payment.docstatus == 1) & (payment.paid_from_account_type == "Cash"))
        .where((reference.reference_doctype == "Purchase Invoice") & reference.reference_name.isin(names))
    ).run()
    entry = frappe.qb.DocType("Journal Entry")
    line = frappe.qb.DocType("Journal Entry Account")
    other = frappe.qb.DocType("Journal Entry Account").as_("other")
    account = frappe.qb.DocType("Account")
    rows += (
        frappe.qb.from_(line)
        .inner_join(entry)
        .on(entry.name == line.parent)
        .inner_join(other)
        .on(other.parent == entry.name)
        .inner_join(account)
        .on(account.name == other.account)
        .select(line.reference_name)
        .where((entry.docstatus == 1) & (line.debit > 0))
        .where((line.reference_type == "Purchase Invoice") & line.reference_name.isin(names))
        .where((account.account_type == "Cash") & (other.credit > 0))
    ).run()
    return paid | {name for (name,) in rows}


def _get_last_payments(names):
    """{invoice: date of its last payment}. Returns are no payments."""
    ledger = frappe.qb.DocType("Payment Ledger Entry")
    return dict(
        (
            frappe.qb.from_(ledger)
            .select(ledger.against_voucher_no, Max(ledger.posting_date))
            .where((ledger.against_voucher_type == "Purchase Invoice") & (ledger.delinked == 0))
            .where(ledger.against_voucher_no.isin(names))
            .where(ledger.voucher_type.isin(["Payment Entry", "Journal Entry"]) & (ledger.amount < 0))
            .groupby(ledger.against_voucher_no)
        ).run()
    )


def _get_invoice_problems(row):
    problems = []
    if row.imported:
        # The tax on imports is paid at the customs, with a goods declaration in place of an invoice.
        return problems
    if not row.tax_id:
        problems.append(_("The supplier has no NTN or CNIC."))
    elif len(row.tax_id) not in BUYER_TAX_ID_LENGTHS:
        problems.append(_("The Tax ID of the supplier is not an NTN or CNIC."))
    if not cstr(row.bill_no).strip():
        problems.append(_("Supplier Invoice No is missing."))
    issued, claimed = getdate(row.bill_date or row.posting_date), getdate(row.posting_date)
    if (claimed.year - issued.year) * 12 + claimed.month - issued.month > CLAIM_PERIODS:
        problems.append(_("The invoice is older than {0} tax periods.").format(CLAIM_PERIODS))
    if not row.sales_tax:
        return problems
    if not row.fbr_invoice_number:
        problems.append(_("The supplier's FBR Invoice Number is missing."))
    if row.taxpayer_status == INACTIVE:
        problems.append(_("The supplier is not on the Active Taxpayers List for sales tax."))
    elif row.taxpayer_status == NOT_REGISTERED:
        problems.append(_("The supplier is not registered for sales tax."))
    if row[MATCH_FIELD] == NOT_IN_LIST:
        problems.append(_("FBR's list does not have the invoice."))
    elif row[MATCH_FIELD] == CANCELLED:
        problems.append(_("The supplier has cancelled the invoice at FBR."))
    elif row[MATCH_FIELD] == AMOUNT_DIFFERS:
        problems.append(_("FBR has another amount."))
    return problems


def _get_payment_problems(row, bought_in_period, in_cash, last_payment):
    if bought_in_period <= BANK_LIMIT:
        return []
    if in_cash:
        return [_("Paid in cash, but above Rs {0} a month the law wants a bank.").format(f"{BANK_LIMIT:,}")]
    due = getdate(add_days(row.bill_date or row.posting_date, PAYMENT_DAYS))
    is_open = flt(row.outstanding_amount) > 0 and due < getdate(nowdate())
    if is_open or (last_payment and getdate(last_payment) > due):
        return [_("Not paid within {0} days.").format(PAYMENT_DAYS)]
    return []
