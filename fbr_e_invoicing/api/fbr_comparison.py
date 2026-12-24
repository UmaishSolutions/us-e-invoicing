"""FBR's own list of invoices against the ones in ERPNext, before the sales tax return is filed.

FBR has no interface to look up what it has recorded, but its portal lets a taxpayer download the
list. The sales in it end up in Annexure-C of the return, and the purchases decide which input tax
FBR accepts. So this is the last moment to find what is missing on either side.
"""

import json
from collections import defaultdict

import frappe
from frappe import _
from frappe.core.doctype.file.utils import find_file_by_url
from frappe.utils import add_days, cint, create_batch, cstr, flt, formatdate, getdate

from fbr_e_invoicing.api import fbr_list
from fbr_e_invoicing.api.build_fbr_payload import get_not_reportable_reason
from fbr_e_invoicing.api.fbr_client import UNCONFIRMED
from fbr_e_invoicing.api.fbr_closing import get_amounts
from fbr_e_invoicing.api.fbr_correction import CANCELLED, EDITED
from fbr_e_invoicing.api.fbr_dashboard import UNCONFIRMED as LOST
from fbr_e_invoicing.api.fbr_dashboard import WAITING, get_open_invoices
from fbr_e_invoicing.api.fbr_purchase import (
    AMOUNT_DIFFERS,
    MATCH_FIELD,
    MATCHES,
    NOT_IN_LIST,
    NUMBER_FIELD,
    get_input_taxes,
    get_seller,
)
from fbr_e_invoicing.api.fbr_purchase import CANCELLED as CANCELLED_AT_FBR
from fbr_e_invoicing.api.fbr_reference import normalise_tax_id
from fbr_e_invoicing.api.fbr_status import FBR_NUMBER, SUPPORTED_DOCTYPES, get_invoice_number
from fbr_e_invoicing.api.fbr_submission import record_fbr_invoice_number

SALES, PURCHASES = "Sales", "Purchases"
PURCHASE_INVOICE = "Purchase Invoice"
# Kinds of differences, in the order in which they are listed.
ONLY_AT_FBR, ONLY_HERE, NOT_REPORTED, STATUS_DIFFERS, OTHER_AMOUNT = KINDS = (
    "Only at FBR",
    "Only in ERPNext",
    "Not Reported",
    "Status Differs",
    "Amount Differs",
)
BALANCED, NEEDS_ATTENTION = "Balanced", "Needs Attention"
# Rounding, for each row of an invoice as well.
TOLERANCE = 1.0
MAX_LISTED = 500
BATCH_SIZE = 1000
# An invoice whose answer was lost is as old as its number, or was sent again for some days.
SEARCH_DAYS = 7


def compare(doc):
    """Fill in an FBR Comparison. Returns {Purchase Invoice: result} for purchases."""
    is_purchases = doc.compare == PURCHASES
    listed = fbr_list.read_list(
        _get_content(doc),
        doc.amount_column,
        doc.status_column,
        party_headings=fbr_list.SELLER_HEADINGS if is_purchases else fbr_list.BUYER_HEADINGS,
    )
    doc.columns = json.dumps(listed.columns)
    doc.amount_column, doc.status_column = listed.amount_column, listed.status_column

    comparison = (_Purchases if is_purchases else _Sales)(doc, listed.invoices)
    comparison.run()
    rows = sorted(comparison.differences, key=lambda row: (KINDS.index(row["kind"]), row["number"]))
    doc.set("differences", [])
    for row in rows[:MAX_LISTED]:
        doc.append("differences", row)
    doc.update(
        {
            "listed_count": len(comparison.listed_amounts),
            "listed_amount": flt(sum(comparison.listed_amounts), 2),
            "invoice_count": len(here := comparison.get_valid_here()),
            "invoice_amount": flt(sum(comparison.get_amount_like_fbr(key) for key in here), 2),
            "without_number_count": comparison.without_number_count,
            "match_count": comparison.match_count,
            "difference_count": len(rows),
            "result": NEEDS_ATTENTION if rows else BALANCED,
        }
    )
    return comparison.results


def _get_content(doc):
    # Somebody else's file may not be read by entering its address here. Of the same file there
    # can be several records, and one that the user may open is enough.
    file = find_file_by_url(doc.file)
    if not file:
        frappe.throw(_("You may not read this file."), frappe.PermissionError)
    content = file.get_content(encodings=[])
    return content.encode() if isinstance(content, str) else content


class _Comparison:
    """`here`: {(doctype, name): invoice} of the period with an FBR Invoice Number."""

    def __init__(self, doc, listed):
        self.doc, self.listed = doc, listed
        self.differences, self.listed_amounts, self.results = [], [], {}
        self.match_count = self.without_number_count = 0
        self.here, self.by_number, self.amounts = {}, {}, {}

    def run(self):
        self.load()
        for number, entry in self.listed.items():
            found = self.by_number.get(number)
            if entry.status != fbr_list.CANCELLED:
                self.listed_amounts.append(self.get_listed_amount(entry, found))
            if not found:
                self.add_unknown(entry)
            elif difference := self.get_difference(entry, found):
                kind, text = difference
                self.add(kind, number, found, entry, text)
            else:
                self.match_count += 1
                self.note(found, MATCHES)
        for key, invoice in self.here.items():
            if invoice.number not in self.listed and self.is_expected(invoice):
                self.add(ONLY_HERE, invoice.number, key, None, self.describe_missing(invoice))
                self.note(key, NOT_IN_LIST)
        self.add_without_number()

    def add_without_number(self):
        """What is in ERPNext without an FBR Invoice Number, so that it cannot be in the list."""

    def note(self, key, result):
        """What a Purchase Invoice is told about this comparison."""

    def add(self, kind, number, key=None, entry=None, text="", suggested=False):
        doctype, name = key or (None, None)
        invoice = self.invoices.get(key) or frappe._dict()
        self.differences.append(
            {
                "kind": kind,
                "number": number,
                "invoice_date": getdate(entry.date if entry else invoice.date),
                "party": (entry.party if entry else "") or invoice.party,
                "document_type": doctype,
                "document_name": name,
                "suggested": cint(suggested),
                "amount_at_fbr": self.get_listed_amount(entry, key) if entry else None,
                "amount_here": self.get_total(key) if key else None,
                "currency": self.doc.currency,
                "what_to_do": text,
            }
        )

    # ------------------------------------------------------------ amounts

    def get_total(self, key):
        return max(self.amounts.get(key) or [0.0], key=abs)

    def get_valid_here(self):
        """Without those that are cancelled at FBR: they are not in FBR's total either."""
        return [key for key, invoice in self.here.items() if self.is_expected(invoice)]

    def get_amount_like_fbr(self, key):
        """With or without the taxes, as in FBR's list. Else the two totals could not be compared."""
        entry = self.listed.get(self.here[key].number)
        if entry:
            listed = self.get_listed_amount(entry, key)
            for amount in self.amounts.get(key) or ():
                if abs(abs(amount) - abs(listed)) <= self.get_tolerance(entry):
                    return amount
        return self.get_total(key)

    def get_tolerance(self, entry):
        return TOLERANCE + 0.01 * len(entry.amounts)

    def is_same(self, amount, entry, key):
        """FBR does not say whether an amount includes the taxes, so either will do."""
        tolerance = self.get_tolerance(entry)
        return any(abs(abs(amount) - abs(other)) <= tolerance for other in self.amounts.get(key) or ())

    def get_listed_amount(self, entry, key=None):
        """The amount in the list, if there are several the one that `key` has as well."""
        amounts = _get_possible_amounts(entry)
        return next((amount for amount in amounts if self.is_same(amount, entry, key)), amounts[0])

    def has_same_amount(self, entry, key):
        return any(self.is_same(amount, entry, key) for amount in _get_possible_amounts(entry))

    def has_other_amount(self, entry, key):
        return bool(entry.amounts) and key in self.amounts and not self.has_same_amount(entry, key)

    def describe_amounts(self, entry, key):
        amounts = (self.get_listed_amount(entry, key), self.amounts[key][1], self.amounts[key][0])
        return _("FBR has {0}, ERPNext has {1} including and {2} excluding taxes.").format(
            *(f"{flt(amount, 2):,.2f}" for amount in amounts)
        )

    def find_same_amount(self, entry, candidates):
        return [key for key in candidates if entry.amounts and self.has_same_amount(entry, key)]


def _get_possible_amounts(entry):
    """The rows of an invoice are its items, or all of them repeat the amount of the invoice."""
    total = flt(sum(entry.amounts), 2)
    return [entry.amounts[0], total] if len(set(entry.amounts)) == 1 else [total]


# ============================================================
# SALES
# ============================================================


class _Sales(_Comparison):
    def load(self):
        """Every invoice with one of the numbers, and everything from around the period."""
        doc, self.invoices = self.doc, {}
        for doctype in SUPPORTED_DOCTYPES:
            frappe.has_permission(doctype, "read", throw=True)
            fields = [
                "name",
                "company",
                "docstatus",
                "customer_name",
                "posting_date",
                "is_return",
                "amended_from",
                "custom_submit_to_fbr",
                NUMBER_FIELD,
                "custom_fbr_sandbox",
                "custom_fbr_datetime",
                "custom_fbr_correction",
            ]
            around = [add_days(doc.from_date, -SEARCH_DAYS), add_days(doc.to_date, SEARCH_DAYS)]
            filters = {"company": doc.company, "docstatus": [">", 0]}
            if doctype == "Sales Invoice":
                # Their POS Invoices are at FBR one by one.
                filters["is_consolidated"] = 0
            rows = frappe.get_all(
                doctype, filters={**filters, "posting_date": ["between", around]}, fields=fields
            )
            known = {row.name for row in rows}
            missing = set(self.listed) - {row[NUMBER_FIELD] for row in rows}
            for batch in create_batch(sorted(missing), BATCH_SIZE):
                rows += [
                    row
                    for row in frappe.get_all(
                        doctype, filters={**filters, NUMBER_FIELD: ["in", batch]}, fields=fields
                    )
                    if row.name not in known
                ]
            for row in rows:
                row.update(
                    doctype=doctype,
                    number=get_invoice_number(row),
                    date=row.posting_date,
                    party=row.customer_name,
                )
                self.invoices[(doctype, row.name)] = row
            self._load_amounts(doctype, [row.name for row in rows])

        from_date, to_date = getdate(doc.from_date), getdate(doc.to_date)
        for key, row in self.invoices.items():
            if not row.number:
                continue
            # A corrected invoice has a cancelled original with the same number.
            if row.docstatus == 1 or row.number not in self.by_number:
                self.by_number[row.number] = key
            if row.docstatus == 1 and from_date <= getdate(row.posting_date) <= to_date:
                self.here[key] = row
        self.unsent = [
            key
            for key, row in self.invoices.items()
            if row.docstatus == 1 and not row.number and cint(row.custom_submit_to_fbr)
        ]
        self.unconfirmed = {
            (row.document_type, row.document_name)
            for row in frappe.get_all(
                "FBR Queue",
                filters={"company": doc.company, "failure_type": UNCONFIRMED},
                fields=["document_type", "document_name"],
            )
        }

    def _load_amounts(self, doctype, names):
        invoice = frappe.qb.DocType(doctype)
        for batch in create_batch(names, BATCH_SIZE):
            for name, row in get_amounts(doctype, invoice.name.isin(batch)).items():
                self.amounts[(doctype, name)] = [row["value"], flt(sum(row.values()), 2)]

    def get_difference(self, entry, key):
        invoice = self.invoices[key]
        correction = invoice.custom_fbr_correction
        if entry.status == fbr_list.CANCELLED and correction != CANCELLED:
            return STATUS_DIFFERS, _(
                "Cancelled at FBR. Use FBR > Record FBR Correction on the invoice, then cancel it."
            )
        if entry.status == fbr_list.EDITED and not correction and not self._is_replacement(invoice):
            return STATUS_DIFFERS, _(
                "Edited at FBR. Use FBR > Record FBR Correction on the invoice, then cancel and amend it."
            )
        if entry.status != fbr_list.CANCELLED and correction == CANCELLED:
            return STATUS_DIFFERS, _(
                "Recorded here as cancelled at FBR, but FBR still has it. Cancel it there."
            )
        if entry.status != fbr_list.CANCELLED and invoice.docstatus == 2:
            return STATUS_DIFFERS, _(
                "Cancelled in ERPNext, but still a sale at FBR. Cancel it in FBR's portal, then use FBR > "
                "Record FBR Correction."
            )
        if entry.status != fbr_list.CANCELLED and self.has_other_amount(entry, key):
            return OTHER_AMOUNT, self.describe_amounts(entry, key)
        return None

    def _is_replacement(self, invoice):
        """It was amended after an edit at FBR, so it has the details that FBR has now."""
        original = self.invoices.get((invoice.doctype, invoice.amended_from))
        if not original and invoice.amended_from:
            original = frappe.db.get_value(
                invoice.doctype, invoice.amended_from, [NUMBER_FIELD, "custom_fbr_correction"], as_dict=True
            )
        return bool(
            original
            and original.custom_fbr_correction == EDITED
            and original[NUMBER_FIELD] == invoice[NUMBER_FIELD]
        )

    def add_unknown(self, entry):
        if entry.status == fbr_list.CANCELLED:
            # It counts for nobody.
            self.match_count += 1
            return
        candidates = self._get_around(entry, self.unsent)
        same = self.find_same_amount(entry, candidates)
        # Not one that never goes to FBR, a return without a note for example.
        same = [key for key in same if key in self.unconfirmed] or [
            key for key in same if not get_not_reportable_reason(frappe.get_doc(*key))
        ]
        if len(same) == 1:
            text = _(
                "This is probably the FBR Invoice Number of {0}, whose answer was lost. Use Enter Numbers."
            ).format(same[0][1])
            return self.add(ONLY_AT_FBR, entry.number, same[0], entry, text, suggested=True)
        if same:
            text = _("The answer to one of these was lost: {0}. Look at the number in FBR's portal.").format(
                ", ".join(name for _doctype, name in same[:5])
            )
        elif twice := self.find_same_amount(entry, self._get_around(entry, self.here, days=1)):
            text = _(
                "Reported twice? {0} has the same amount. If so, cancel this one in FBR's portal."
            ).format(", ".join(name for _doctype, name in twice[:5]))
        else:
            text = _("ERPNext does not know this invoice. Look at it in FBR's portal.")
        self.add(ONLY_AT_FBR, entry.number, None, entry, text)

    def add_without_number(self):
        found = {(row["document_type"], row["document_name"]) for row in self.differences}
        # All of them, also those that this user may not open: the result is there for everybody.
        for row in get_open_invoices(
            self.doc.company, self.doc.from_date, self.doc.to_date, ignore_permissions=True
        ):
            key = (row.doctype, row.name)
            if key in self.invoices:
                self.without_number_count += 1
                if key not in found:
                    self.add(NOT_REPORTED, "", key, None, self._describe_state(row))

    def _describe_state(self, row):
        return (
            {
                WAITING: _("It is waiting for the connection to FBR."),
                LOST: _("The answer to it was lost. Look it up in FBR's portal, then open it here."),
            }.get(row.state)
            or row.message
            or _("FBR does not have it yet. Open it and use FBR > Post to FBR.")
        )

    def _get_around(self, entry, keys, days=SEARCH_DAYS):
        date = getdate(entry.date)
        return [
            key
            for key in keys
            if getdate(add_days(date, -days)) <= getdate(self.invoices[key].posting_date) <= date
        ]

    def is_expected(self, invoice):
        return invoice.custom_fbr_correction != CANCELLED

    def describe_missing(self, invoice):
        if invoice.custom_fbr_datetime and getdate(invoice.custom_fbr_datetime) > getdate(self.doc.to_date):
            return _("Reported on {0}, so it may be in the list of the next period.").format(
                formatdate(invoice.custom_fbr_datetime)
            )
        return _("FBR's list does not have it. Look the number up in FBR's portal.")


# ============================================================
# PURCHASES
# ============================================================


class _Purchases(_Comparison):
    def load(self):
        doc, self.invoices = self.doc, {}
        frappe.has_permission(PURCHASE_INVOICE, "read", throw=True)
        fields = [
            "name",
            "supplier",
            "supplier_name",
            "posting_date",
            "bill_date",
            "base_net_total",
            "base_grand_total",
            "is_return",
            NUMBER_FIELD,
        ]
        filters = {"company": doc.company, "docstatus": 1, "is_opening": ["!=", "Yes"]}
        period = ["between", [doc.from_date, doc.to_date]]
        rows = {
            row.name: row
            for row in frappe.get_all(
                PURCHASE_INVOICE,
                filters=filters,
                or_filters={"posting_date": period, "bill_date": period},
                fields=fields,
            )
        }
        for batch in create_batch(sorted(self.listed), BATCH_SIZE):
            for row in frappe.get_all(
                PURCHASE_INVOICE, filters={**filters, NUMBER_FIELD: ["in", batch]}, fields=fields
            ):
                rows.setdefault(row.name, row)
        self.suppliers = defaultdict(list)
        for row in frappe.get_all(
            "Supplier",
            or_filters={"tax_id": ["is", "set"], "custom_cnic": ["is", "set"]},
            fields=["name", "tax_id", "custom_cnic"],
        ):
            for tax_id in {normalise_tax_id(row.tax_id), normalise_tax_id(row.custom_cnic)} - {""}:
                self.suppliers[tax_id].append(row.name)
        with_tax_id = {name for names in self.suppliers.values() for name in names}
        for row in rows.values():
            row.update(
                number=row[NUMBER_FIELD], date=row.bill_date or row.posting_date, party=row.supplier_name
            )
            key = (PURCHASE_INVOICE, row.name)
            self.invoices[key] = row
            self.amounts[key] = [flt(row.base_net_total), flt(row.base_grand_total)]
            is_in_period = getdate(doc.from_date) <= getdate(row.date) <= getdate(doc.to_date)
            if is_in_period and not row.number and not row.is_return and row.supplier in with_tax_id:
                self.without_number_count += 1
            # Numbers of FBR's older POS system are in no list of digital invoices.
            if FBR_NUMBER.fullmatch(cstr(row.number)):
                self.by_number.setdefault(row.number, key)
                if is_in_period:
                    self.here[key] = row
        # Withholding tax and freight are not in FBR's amounts.
        for batch in create_batch(list(rows), BATCH_SIZE):
            taxes = get_input_taxes(batch)
            for name in batch:
                amounts = self.amounts[(PURCHASE_INVOICE, name)]
                amounts.insert(1, flt(amounts[0] + sum((taxes.get(name) or {}).values()), 2))

    def note(self, key, result):
        self.results[key[1]] = result

    def get_difference(self, entry, key):
        if entry.status == fbr_list.CANCELLED:
            self.note(key, CANCELLED_AT_FBR)
            return STATUS_DIFFERS, _(
                "The supplier has cancelled this invoice at FBR: its input tax cannot be claimed."
            )
        if self.has_other_amount(entry, key):
            self.note(key, AMOUNT_DIFFERS)
            return OTHER_AMOUNT, self.describe_amounts(entry, key)
        return None

    def add_unknown(self, entry):
        if entry.status == fbr_list.CANCELLED:
            self.match_count += 1
            return
        seller = get_seller(entry.number)
        suppliers = self.suppliers.get(seller) or []
        without_number = [
            key for key, row in self.invoices.items() if row.supplier in suppliers and not row.number
        ]
        found = self.find_same_amount(entry, without_number)
        # The list does not say what is a note of the supplier, unless its amount is negative.
        is_note = sum(entry.amounts) < 0
        same = [key for key in found if bool(self.invoices[key].is_return) == is_note]
        returns = [name for (_doctype, name) in found if self.invoices[(_doctype, name)].is_return]
        if len(same) == 1:
            text = _("This is probably the FBR Invoice Number of {0}. Use Enter Numbers.").format(same[0][1])
            return self.add(ONLY_AT_FBR, entry.number, same[0], entry, text, suggested=True)
        if same:
            text = _("It belongs to one of these: {0}. Enter it there.").format(
                ", ".join(name for _doctype, name in same[:5])
            )
        elif suppliers:
            text = _("There is no Purchase Invoice from {0} for it yet.").format(", ".join(suppliers[:3]))
            if returns:
                text += " " + _("If it is their note for the return {0}, enter the number there.").format(
                    ", ".join(returns[:3])
                )
        else:
            text = _("No Supplier has the NTN or CNIC {0}.").format(seller)
        self.add(ONLY_AT_FBR, entry.number, None, entry, text)

    def is_expected(self, invoice):
        return True

    def describe_missing(self, invoice):
        return _(
            "The supplier has not reported this invoice to FBR. Ask for it before you claim the input tax."
        )


def save_results(results):
    """Tell the Purchase Invoices, for the FBR Input Tax Report."""
    names = defaultdict(list)
    for name, result in results.items():
        names[result].append(name)
    for result, invoices in names.items():
        for batch in create_batch(invoices, BATCH_SIZE):
            frappe.db.set_value(
                PURCHASE_INVOICE, {"name": ["in", batch]}, MATCH_FIELD, result, update_modified=False
            )


# ============================================================
# ENTERING THE NUMBERS THAT WERE FOUND
# ============================================================


def enter_numbers(rows):
    """Give the suggested invoices their numbers. Returns [(invoice, why not)]."""
    skipped = []
    for row in rows:
        save_point = f"fbr_{frappe.generate_hash(length=8)}"
        frappe.db.savepoint(save_point)
        try:
            if row.document_type == PURCHASE_INVOICE:
                invoice = frappe.get_doc(PURCHASE_INVOICE, row.document_name, for_update=True)
                if invoice.get(NUMBER_FIELD):
                    frappe.throw(_("It has a number by now."))
                invoice.set(NUMBER_FIELD, row.number)
                invoice.save()
            else:
                record_fbr_invoice_number(
                    row.document_type, row.document_name, row.number, cstr(fbr_list.get_date(row.number))
                )
        except (frappe.ValidationError, frappe.PermissionError) as error:
            frappe.db.rollback(save_point=save_point)
            frappe.clear_last_message()
            skipped.append((row.document_name, cstr(error)))
    return skipped
