"""Four annexes of the sales tax return, with the columns that the Sales Tax Rules, 2006 give them:

- B (imports) and D (exports), from the FBR Goods Declarations
- C1 (payments received for invoices), which SRO 578(I)/2025 has added
- I (debit and credit notes)

A return is invalid if an annex that applies to somebody is not filled in, rule 18(1).
"""

from collections import defaultdict

import frappe
from frappe.query_builder.functions import Sum
from frappe.utils import cint, create_batch, cstr, flt

from fbr_e_invoicing.api.build_fbr_payload import format_rate, get_in_sales_tax_mode
from fbr_e_invoicing.api.fbr_annex import DATE, MONEY, NUMBER, TEXT, get_line, get_supplier_type
from fbr_e_invoicing.api.fbr_customs import EXPORT, IMPORT, get_declared_items
from fbr_e_invoicing.api.fbr_purchase import BATCH_SIZE, get_purchased_items, get_purchases
from fbr_e_invoicing.api.fbr_reference import get_buyer_identity, map_uom, normalise_tax_id
from fbr_e_invoicing.api.fbr_status import get_invoice_number
from fbr_e_invoicing.fbr_e_invoicing.report.fbr_sales_tax_report.fbr_sales_tax_report import (
    get_data,
    get_export_invoices,
    get_rows_of,
)

ANNEX_B, ANNEX_C1, ANNEX_D, ANNEX_I = "Annex-B", "Annex-C1", "Annex-D", "Annex-I"
CREDIT_NOTE, DEBIT_NOTE = "Credit Note", "Debit Note"

PARTY = (("NTN", TEXT), ("CNIC", TEXT), ("Name", TEXT), ("Type", TEXT))
DECLARATION = (
    ("Collectorate", TEXT),
    ("GD Type", TEXT),
    ("GD Number", TEXT),
    ("GD Date", DATE),
    ("HS Code", TEXT),
)
NOTE_AMOUNTS = (
    ("Quantity", NUMBER),
    ("Value Excluding Sales Tax", MONEY),
    ("Sales Tax/FED in ST Mode", MONEY),
    ("ST Withheld", MONEY),
)


def put_below(heading, columns):
    return tuple((f"{heading}: {name}", fieldtype) for name, fieldtype in columns)


INVOICE, PAYMENT, NOTE = "Invoice", "Payment", "Debit/Credit Note"
ORIGINAL, REVISED, DIFFERENCE = "Original Invoice", "Revised Invoice", "Difference Adjustable"
# FBR's own words, which are not translated: (name of the column, type). Where the same name stands below
# several headings, the heading goes before it.
COLUMNS = {
    ANNEX_B: (
        ("Sr.", TEXT),
        *DECLARATION,
        ("Type", TEXT),
        ("Sales Tax Rate", TEXT),
        ("Quantity, in case of Edible Oil (MT) and Ship for Breaking (LDT)", NUMBER),
        ("Sales Taxable Value of Imports", MONEY),
        ("Sales Tax Paid at Import Stage", MONEY),
        ("Value Addition Tax paid at Import Stage", MONEY),
        ("FED Paid at Import Stage", MONEY),
        ("FED @ Rs. 1/Kg on Edible Oil", MONEY),
        ("Cash Number", TEXT),
        ("Cash Date", DATE),
    ),
    ANNEX_C1: (
        ("S. No.", TEXT),
        *PARTY,
        *put_below(INVOICE, (("Number", TEXT), ("Date", DATE), ("HS Code", TEXT), ("Amount", MONEY))),
        *put_below(
            PAYMENT,
            (("Date", DATE), ("Amount Received", MONEY), ("Cheque No", TEXT), ("Issuing bank", TEXT)),
        ),
    ),
    ANNEX_D: (
        ("Sr.", TEXT),
        *DECLARATION,
        ("Value of Exports in Pak Rupees", MONEY),
        ("Value of Short Shipment", MONEY),
        ("Value of Goods Actually Shipped", MONEY),
        ("Value of Goods Admissible for Refund", MONEY),
        ("MR/Consignment Shipping No.", TEXT),
        ("MR/Consignment Shipping Date", DATE),
    ),
    ANNEX_I: (
        ("Sr.", TEXT),
        *PARTY,
        *put_below(NOTE, (("Number", TEXT), ("Date", DATE), ("Type", TEXT), ("Reason", TEXT))),
        *put_below(
            ORIGINAL,
            (("Type", TEXT), ("Number", TEXT), ("Date", DATE), ("Sale/Purchase Type", TEXT), *NOTE_AMOUNTS),
        ),
        *put_below(REVISED, NOTE_AMOUNTS),
        *put_below(DIFFERENCE, NOTE_AMOUNTS),
    ),
}

# What rows 3 and 4 of the return call the two kinds of imports
CAPITAL_GOODS, OTHER_IMPORTS = "Capital Goods / Fixed Assets", "Imports excluding fixed assets"
SHIPS_FOR_BREAKING = "8908"
# The oils in chapter 15 of the Customs Tariff
EDIBLE_OILS = {str(heading) for heading in range(1507, 1519)}
KILOGRAMS = {"KG": 1, "MT": 1000}


def get_party(tax_id, name, registration):
    tax_id = normalise_tax_id(tax_id)
    is_cnic = len(tax_id) == 13
    return {
        "NTN": "" if is_cnic else tax_id,
        "CNIC": tax_id if is_cnic else "",
        "Name": name,
        "Type": registration,
    }


# ============================================================
# IMPORTS AND EXPORTS
# ============================================================


def get_annex_b(company, from_date, to_date):
    lines = []
    for number, row in enumerate(get_declared_items(company, from_date, to_date, IMPORT), 1):
        quantity, oil_duty = _get_oil_or_ship(row)
        rate_is_known = row.sales_tax_rate or not row.sales_tax
        values = {
            "Sr.": str(number),
            **_get_declaration(row),
            "Type": CAPITAL_GOODS if cint(row.is_fixed_asset) else OTHER_IMPORTS,
            "Sales Tax Rate": format_rate(row.sales_tax_rate) if rate_is_known else "",
            "Quantity, in case of Edible Oil (MT) and Ship for Breaking (LDT)": quantity,
            "Sales Taxable Value of Imports": row.taxable_value,
            "Sales Tax Paid at Import Stage": row.sales_tax,
            "Value Addition Tax paid at Import Stage": row.additional_sales_tax,
            "FED Paid at Import Stage": flt(row.fed - oil_duty, 2),
            "FED @ Rs. 1/Kg on Edible Oil": oil_duty,
            "Cash Number": row.cash_no,
            "Cash Date": row.cash_date,
        }
        lines.append(get_line(COLUMNS[ANNEX_B], company, values))
    return lines


def _get_oil_or_ship(row):
    """(quantity, excise duty of a rupee per kilogram). FBR asks for the quantity of these goods only."""
    heading, uom = cstr(row.hs_code)[:4], map_uom(row.uom)
    if heading == SHIPS_FOR_BREAKING:
        return row.qty, 0.0
    if heading not in EDIBLE_OILS or uom not in KILOGRAMS:
        return None, 0.0
    kilograms = flt(row.qty) * KILOGRAMS[uom]
    return kilograms / 1000, flt(row.fed) if abs(flt(row.fed) - kilograms) < 1 else 0.0


def _get_declaration(row):
    return {
        "Collectorate": row.collectorate,
        "GD Type": row.gd_type,
        "GD Number": row.gd_no,
        "GD Date": row.gd_date,
        "HS Code": row.hs_code,
    }


def get_annex_d(company, from_date, to_date):
    """Which part of the value is admissible for a refund stays empty: only the exporter knows."""
    lines = []
    for number, row in enumerate(get_declared_items(company, from_date, to_date, EXPORT), 1):
        values = {
            "Sr.": str(number),
            **_get_declaration(row),
            "Value of Exports in Pak Rupees": row.value,
            "Value of Short Shipment": row.short_shipped,
            "Value of Goods Actually Shipped": flt(row.value - row.short_shipped, 2),
            "MR/Consignment Shipping No.": row.consignment_no,
            "MR/Consignment Shipping Date": row.consignment_date,
        }
        lines.append(get_line(COLUMNS[ANNEX_D], company, values))
    return lines


# ============================================================
# PAYMENTS RECEIVED
# ============================================================


def get_annex_c1(company, from_date, to_date):
    """One line for each payment and invoice."""
    payments = _get_payments(company, from_date, to_date)
    invoices = _get_paid_invoices({row.invoice for row in payments})
    abroad = _get_abroad(company, invoices.values())
    details = _get_payment_details(payments)
    lines = []
    for row in payments:
        invoice = invoices.get(row.invoice)
        if not invoice or invoice.name in abroad:
            continue
        reference_no, bank = details.get((row.voucher_type, row.voucher_no)) or ("", "")
        values = {
            "S. No.": str(len(lines) + 1),
            **get_party(invoice.tax_id, invoice.customer_name, invoice.registration),
            f"{INVOICE}: Number": get_invoice_number(invoice) or invoice.name,
            f"{INVOICE}: Date": invoice.posting_date,
            f"{INVOICE}: HS Code": ", ".join(invoice.hs_codes),
            f"{INVOICE}: Amount": invoice.base_grand_total,
            f"{PAYMENT}: Date": row.posting_date,
            f"{PAYMENT}: Amount Received": flt(row.amount, 2),
            f"{PAYMENT}: Cheque No": reference_no,
            f"{PAYMENT}: Issuing bank": bank,
        }
        lines.append(get_line(COLUMNS[ANNEX_C1], company, values))
    return lines


def _get_payments(company, from_date, to_date):
    """What Payment Entries and Journal Entries have settled, and what was paid with the invoice itself."""
    ledger = frappe.qb.DocType("Payment Ledger Entry")
    return (
        frappe.qb.from_(ledger)
        .select(
            ledger.voucher_type,
            ledger.voucher_no,
            ledger.against_voucher_no.as_("invoice"),
            ledger.posting_date,
            (Sum(ledger.amount) * -1).as_("amount"),
        )
        .where((ledger.company == company) & (ledger.delinked == 0) & (ledger.amount < 0))
        .where((ledger.account_type == "Receivable") & (ledger.against_voucher_type == "Sales Invoice"))
        .where(
            ledger.voucher_type.isin(["Payment Entry", "Journal Entry"])
            # Not what a return takes off
            | ((ledger.voucher_type == "Sales Invoice") & (ledger.voucher_no == ledger.against_voucher_no))
        )
        .where(ledger.posting_date[from_date:to_date])
        .groupby(ledger.voucher_type, ledger.voucher_no, ledger.against_voucher_no, ledger.posting_date)
        .orderby(ledger.posting_date)
        .orderby(ledger.voucher_no)
        .orderby(ledger.against_voucher_no)
    ).run(as_dict=True)


def _get_paid_invoices(names):
    invoices = {}
    for batch in create_batch(sorted(names), BATCH_SIZE):
        for row in frappe.get_all(
            "Sales Invoice",
            # One that sums up POS Invoices has no buyer of its own.
            filters={"name": ["in", batch], "docstatus": 1, "is_return": 0, "is_consolidated": 0},
            fields=[
                "name",
                "company",
                "customer",
                "customer_name",
                "posting_date",
                "base_grand_total",
                "custom_fbr_invoice_number",
                "custom_fbr_sandbox",
            ],
        ):
            invoices[row.name] = frappe._dict(row, hs_codes=[])
        for item in frappe.get_all(
            "Sales Invoice Item",
            filters={"parenttype": "Sales Invoice", "parent": ["in", batch], "custom_hs_code": ["is", "set"]},
            fields=["parent", "custom_hs_code"],
            order_by="parent asc, idx asc",
        ):
            invoice = invoices.get(item.parent)
            if invoice and item.custom_hs_code not in invoice.hs_codes:
                invoice.hs_codes.append(item.custom_hs_code)
    customers = {
        row.name: get_buyer_identity(row)
        for row in frappe.get_all(
            "Customer",
            filters={"name": ["in", list({row.customer for row in invoices.values()})]},
            fields=["name", "tax_id", "ntn", "nic", "custom_fbr_registration_type"],
        )
    }
    for invoice in invoices.values():
        invoice.tax_id, invoice.registration = customers[invoice.customer]
    return invoices


def _get_abroad(company, invoices):
    """The annex is about domestic sales."""
    dates = [invoice.posting_date for invoice in invoices]
    if not dates:
        return set()
    return set(get_export_invoices(company, min(dates), max(dates), ignore_permissions=True))


def _get_payment_details(payments):
    """{(doctype, name): (number of the cheque or transfer, bank of the buyer)}"""
    names = defaultdict(set)
    for row in payments:
        names[row.voucher_type].add(row.voucher_no)
    details = {}
    for batch in create_batch(sorted(names["Payment Entry"]), BATCH_SIZE):
        entries = frappe.get_all(
            "Payment Entry",
            filters={"name": ["in", batch]},
            fields=["name", "reference_no", "party_bank_account"],
        )
        accounts = {row.party_bank_account for row in entries} - {None, ""}
        banks = dict(
            frappe.get_all(
                "Bank Account",
                filters={"name": ["in", list(accounts)]},
                fields=["name", "bank"],
                as_list=True,
            )
        )
        for row in entries:
            details["Payment Entry", row.name] = row.reference_no, banks.get(row.party_bank_account)
    for batch in create_batch(sorted(names["Journal Entry"]), BATCH_SIZE):
        for row in frappe.get_all(
            "Journal Entry", filters={"name": ["in", batch]}, fields=["name", "cheque_no"]
        ):
            details["Journal Entry", row.name] = row.cheque_no, None
    return details


# ============================================================
# DEBIT AND CREDIT NOTES
# ============================================================


def get_annex_i(company, from_date, to_date):
    """One line for each item of a note. Purchases come first, as in the totals below the annex."""
    notes = [
        *_get_notes_on_purchases(company, from_date, to_date),
        *_get_notes_on_sales(company, from_date, to_date),
    ]
    names = [name for name, _fieldtype in NOTE_AMOUNTS]
    lines = []
    for number, note in enumerate(notes, 1):
        # The amounts of a note are negative if it takes something off.
        difference = [0.0 - flt(amount) for amount in note.amounts]
        revised = [flt(before - less, 4) for before, less in zip(note.original, difference, strict=True)]
        values = {
            "Sr.": str(number),
            **get_party(note.tax_id, note.party_name, note.registration),
            f"{NOTE}: Number": note.number,
            f"{NOTE}: Date": note.date,
            f"{NOTE}: Type": note.type,
            f"{NOTE}: Reason": note.reason,
            f"{ORIGINAL}: Type": note.original_type,
            f"{ORIGINAL}: Number": note.original_number,
            f"{ORIGINAL}: Date": note.original_date,
            f"{ORIGINAL}: Sale/Purchase Type": note.sale_type,
        }
        amounts = {DIFFERENCE: difference}
        if note.original_number:
            amounts |= {ORIGINAL: note.original, REVISED: revised}
        for heading, row in amounts.items():
            values |= {f"{heading}: {name}": amount for name, amount in zip(names, row, strict=True)}
        lines.append(get_line(COLUMNS[ANNEX_I], company, values))
    return lines


def _get_notes_on_sales(company, from_date, to_date):
    filters = frappe._dict(company=company, from_date=from_date, to_date=to_date)
    rows = [row for row in get_data(filters) if row.kind in (CREDIT_NOTE, DEBIT_NOTE) and not row.service_tax]
    originals = defaultdict(list)
    for doctype in {row.doctype for row in rows}:
        names = {row.return_against for row in rows if row.doctype == doctype and row.return_against}
        for row in get_rows_of(doctype, names):
            originals[row.name].append(row)
    notes = []
    for row in rows:
        found = _find_original(row, originals[row.return_against], "item_row", row.original_row)
        first = found[0] if found else frappe._dict()
        notes.append(
            frappe._dict(
                tax_id=row.buyer_tax_id,
                party_name=row.customer_name,
                registration=row.registration,
                number=row.fbr_invoice_number or row.name,
                date=row.posting_date,
                type=row.kind,
                reason=row.note_reason,
                original_type=first.kind,
                original_number=first.fbr_invoice_number or first.name,
                original_date=first.posting_date,
                sale_type=row.sale_type,
                original=_add_up([_get_sold(other) for other in found]),
                amounts=_get_sold(row),
            )
        )
    return notes


def _get_sold(row):
    in_mode = get_in_sales_tax_mode(row.sale_type, row.fed)
    return row.qty, row.value, flt(row.sales_tax + in_mode, 2), row.sales_tax_withheld


def _get_notes_on_purchases(company, from_date, to_date):
    invoices = [row for row in get_purchases(company, from_date, to_date) if cint(row.is_return)]
    if not invoices:
        return []
    names = [row.name for row in invoices]
    returns = {
        row.name: row
        for row in frappe.get_all(
            "Purchase Invoice",
            filters={"name": ["in", names]},
            fields=["name", "return_against", "custom_fbr_note_reason"],
        )
    }
    originals = _get_original_purchases({row.return_against for row in returns.values()} - {None, ""})
    items = get_purchased_items(names)
    notes = []
    for invoice in invoices:
        details = returns[invoice.name]
        original = originals.get(details.return_against) or frappe._dict(items=[])
        for row in items[invoice.name]:
            found = _find_original(row, original["items"], "name", row.purchase_invoice_item)
            bought = _get_bought(row)
            notes.append(
                frappe._dict(
                    tax_id=invoice.tax_id,
                    party_name=invoice.supplier_name,
                    registration=get_supplier_type(invoice, bought[2]),
                    number=invoice.fbr_invoice_number or invoice.name,
                    date=invoice.posting_date,
                    type=DEBIT_NOTE,
                    reason=details.custom_fbr_note_reason,
                    original_type="Purchase Invoice" if original.number else None,
                    original_number=original.number,
                    original_date=original.date,
                    sale_type=_get_sale_type(row),
                    original=_add_up([_get_bought(other) for other in found]),
                    amounts=bought,
                )
            )
    return notes


def _get_original_purchases(names):
    originals = {}
    for batch in create_batch(sorted(names), BATCH_SIZE):
        items = get_purchased_items(batch)
        for row in frappe.get_all(
            "Purchase Invoice",
            filters={"name": ["in", batch]},
            fields=["name", "bill_no", "bill_date", "posting_date", "custom_fbr_invoice_number"],
        ):
            originals[row.name] = frappe._dict(
                number=row.custom_fbr_invoice_number or row.bill_no or row.name,
                date=row.bill_date or row.posting_date,
                items=items[row.name],
            )
    return originals


def _get_sale_type(row):
    return row.item_code and frappe.get_cached_value("Item", row.item_code, "custom_sale_type")


def _get_bought(row):
    tax = flt(row.sales_tax + get_in_sales_tax_mode(_get_sale_type(row), row.fed), 2)
    # What was withheld is known for a whole invoice only, and a return does not change it.
    return flt(row.qty), flt(row.base_net_amount), tax, 0.0


def _find_original(row, candidates, fieldname, original_row):
    """The row that a note refers to, or else those of the same item: a note can be written by hand."""
    linked = [other for other in candidates if original_row and other[fieldname] == original_row]
    return linked or [other for other in candidates if other.item_code == row.item_code]


def _add_up(rows):
    return [sum(amounts) for amounts in zip(*rows, strict=True)] if rows else [0.0] * len(NOTE_AMOUNTS)
