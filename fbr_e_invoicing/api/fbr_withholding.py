"""Income tax that is withheld from suppliers, or collected from customers (sections 153, 155, 233,
236G and 236H of the Income Tax Ordinance).

ERPNext calculates the tax from a Tax Withholding Category, which has a rate for each Tax Withholding
Group. Nobody has to choose the group: it follows from the type of the supplier and from whether they
file income tax returns, because the rate of those who do not is usually twice as high.

What was withheld is in ERPNext's Tax Withholding Entries. The statement (section 165) and the
certificates (section 164, rule 42) are made from them.
"""

from bisect import bisect_left, bisect_right
from collections import defaultdict

import frappe
from frappe import _
from frappe.permissions import get_allowed_docs_for_doctype, get_user_permissions
from frappe.utils import add_days, cint, cstr, flt, getdate

from fbr_e_invoicing.api.build_fbr_payload import get_address
from fbr_e_invoicing.api.fbr_taxpayer import (
    CNIC,
    FILER,
    FILER_FIELD,
    NON_FILER,
    NTN,
    NUMBER_FIELDS,
    TYPE_FIELDS,
    format_cnic,
    get_number_on_invoices,
    get_numbers,
)

CATEGORY = "Tax Withholding Category"
ENTRY = "Tax Withholding Entry"
DEPOSIT, CERTIFICATE = "FBR Tax Deposit", "FBR Withholding Certificate"
SECTION_FIELD = "custom_fbr_section"
CATEGORY_FIELD, GROUP_FIELD = "tax_withholding_category", "tax_withholding_group"
INCOME_TAX_ACCOUNT, SALES_TAX_ACCOUNT = "Income Tax Withheld by Customers", "Sales Tax Withheld by Customers"
# So many are created while somebody waits. The next click goes on from there.
MAX_CERTIFICATES = 200
KINDS = COMPANY, OTHERS = "Company", "Individual or AOP"


def get_group_name(kind, is_filer=True):
    return kind if is_filer else f"{kind}, Non-Filer"


GROUPS = tuple(get_group_name(kind, is_filer) for is_filer in (True, False) for kind in KINDS)


# ============================================================
# WHICH RATE
# ============================================================


def get_group(doctype, party):
    """The group of a Customer or Supplier. Only who is known not to file pays more."""
    kind = COMPANY if party.get(TYPE_FIELDS[doctype]) == COMPANY else OTHERS
    return get_group_name(kind, party.get(FILER_FIELD) != NON_FILER)


def get_groups_with_rates(category):
    if not category:
        return set()
    return {cstr(row.tax_withholding_group) for row in frappe.get_cached_doc(CATEGORY, category).rates}


def get_rate(category, group, date):
    """In percent, 0 if the category has none for this group."""
    return next(
        (
            flt(row.tax_withholding_rate)
            for row in frappe.get_cached_doc(CATEGORY, category).rates
            if row.tax_withholding_group == group
            and getdate(row.from_date) <= getdate(date) <= getdate(row.to_date)
        ),
        0.0,
    )


def find_group(category, group, doctype, party):
    """The group to use with this category. What somebody has chosen stays, if there is a rate for it
    and the choice was not about filers."""
    offered = get_groups_with_rates(category)
    group = cstr(group)
    if offered & set(GROUPS):
        return get_group(doctype, party) if group in ("", *GROUPS) or group not in offered else group
    if group not in offered and len(offered) == 1:
        # The categories of this app used to have one rate each, for a group of the same name.
        return next(iter(offered))
    return group


def set_group_of_party(doc, method=None):
    """`validate` of Customer and Supplier, once the filer status is known."""
    category = doc.get(CATEGORY_FIELD)
    if not category:
        return
    group = find_group(category, doc.get(GROUP_FIELD), doc.doctype, doc)
    if group != cstr(doc.get(GROUP_FIELD)):
        doc.set(GROUP_FIELD, group)
    if doc.doctype == "Customer" and doc.has_value_changed(CATEGORY_FIELD) and _is_asset(category):
        frappe.msgprint(
            _(
                "{0} adds tax to the invoices of this customer. If the customer withholds tax from "
                "you, leave the category blank and enter the tax on the Payment Entry."
            ).format(frappe.bold(category)),
            title=_("Tax Withheld by the Customer"),
            indicator="orange",
        )


def warn_about_type(doc, method=None):
    """`validate` of Supplier. ERPNext takes every new supplier for a Company, and those pay less income
    tax than people."""
    fields = (TYPE_FIELDS[doc.doctype], CATEGORY_FIELD, *NUMBER_FIELDS[doc.doctype])
    if is_person_as_company(doc.doctype, doc) and any(doc.has_value_changed(field) for field in fields):
        frappe.msgprint(
            _(
                "{0} has a CNIC and no NTN, so this is probably a person. Then choose Individual as the "
                "Supplier Type: more income tax is withheld from people than from companies."
            ).format(frappe.bold(doc.supplier_name)),
            title=_("Tax Withholding"),
            indicator="orange",
        )


def is_person_as_company(doctype, party):
    """A company is registered with an NTN. Only people have a CNIC."""
    if party.get(TYPE_FIELDS[doctype]) != COMPANY:
        return False
    kinds = set(get_numbers(doctype, party).values())
    return CNIC in kinds and NTN not in kinds


def _is_asset(category):
    """Tax that is collected for FBR is owed to it. An asset is what others have withheld."""
    accounts = [row.account for row in frappe.get_cached_doc(CATEGORY, category).accounts]
    return any(frappe.get_cached_value("Account", account, "root_type") == "Asset" for account in accounts)


def _get_party(doc):
    """(Customer or Supplier, name) of a document that withholds tax."""
    if doc.doctype in ("Payment Entry", "Journal Entry"):
        rows = [doc] if doc.doctype == "Payment Entry" else doc.accounts
        return next(
            ((row.party_type, row.party) for row in rows if row.party_type in TYPE_FIELDS and row.party),
            (None, None),
        )
    doctype = "Supplier" if doc.doctype == "Purchase Invoice" else "Customer"
    return doctype, doc.get(doctype.lower())


def _get_categories(doc, doctype, party):
    if doc.doctype in ("Payment Entry", "Journal Entry"):
        return [doc.get(CATEGORY_FIELD)]
    # ERPNext fills in the rows later than this, first from the Item.
    item_field = (
        "purchase_tax_withholding_category" if doctype == "Supplier" else "sales_tax_withholding_category"
    )
    return [
        row.get(CATEGORY_FIELD)
        or (row.item_code and frappe.get_cached_value("Item", row.item_code, item_field))
        or party.get(CATEGORY_FIELD)
        for row in doc.items
    ]


def set_group(doc, method=None):
    """`before_validate` of what withholds tax. Without a rate for the group ERPNext would refuse it."""
    doctype, name = _get_party(doc)
    if not name:
        return
    # A new Purchase Invoice gets its tick from the supplier later than this.
    if not cint(doc.get("apply_tds")) and not (doc.doctype == "Purchase Invoice" and doc.is_new()):
        return
    party = _get_facts(doctype, name)
    categories = [category for category in dict.fromkeys(_get_categories(doc, doctype, party)) if category]
    for category in categories:
        group = cstr(doc.get(GROUP_FIELD) or party[GROUP_FIELD])
        offered = get_groups_with_rates(category)
        if doc.get(GROUP_FIELD) and group in offered:
            continue
        group = find_group(category, group, doctype, party)
        if offered & set(GROUPS) and group not in offered:
            frappe.throw(
                _(
                    "{0} has no rate for {1}, which {2} belongs to. Untick the tax withholding and enter "
                    "the tax as a deduction in the taxes table."
                ).format(frappe.bold(category), frappe.bold(_(group)), frappe.bold(name)),
                title=_("Tax Withholding"),
            )
        doc.set(GROUP_FIELD, group or None)


def _get_facts(doctype, name):
    return frappe.db.get_value(
        doctype, name, ["name", TYPE_FIELDS[doctype], FILER_FIELD, CATEGORY_FIELD, GROUP_FIELD], as_dict=True
    )


def warn_about_group(doc, method=None):
    """`validate`, after ERPNext has calculated the tax: whether the rate fits the supplier."""
    group = cstr(doc.get(GROUP_FIELD))
    if group not in GROUPS or not any(flt(row.tax_rate) for row in doc.get("tax_withholding_entries") or []):
        return
    doctype, name = _get_party(doc)
    party = _get_facts(doctype, name)
    expected = get_group(doctype, party)
    if group != expected:
        text = _("Tax is withheld at the rate for {0}, but {1} belongs to {2}.").format(
            frappe.bold(_(group)), frappe.bold(name), frappe.bold(_(expected))
        )
    elif party[FILER_FIELD] not in (FILER, NON_FILER):
        text = _(
            "It is not known whether {0} is a filer of income tax. Tax is withheld at the rate of filers. "
            "Ask FBR by SMS and enter the Filer Status."
        ).format(frappe.bold(name))
    else:
        return
    frappe.msgprint(text, indicator="orange", alert=True)


# ============================================================
# WHAT WAS WITHHELD
# ============================================================


def get_entries(company, from_date, to_date, section=None, party_type=None, party=None):
    """What was withheld or collected in a period, by date.

    ERPNext keeps an entry on each document that has to do with a deduction, and marks all but one
    of them as duplicates.
    """
    filters = {
        "company": company,
        "docstatus": 1,
        "withholding_name": ["is", "set"],
        "withholding_date": ["between", [getdate(from_date), getdate(to_date)]],
        "status": ["in", ["Settled", "Over Withheld"]],
    }
    if party_type:
        filters["party_type"] = party_type
    if party:
        filters["party"] = party
    sections = {
        row.name: row
        for row in frappe.get_all(CATEGORY, fields=["name", "category_name", f"{SECTION_FIELD} as section"])
    }
    rows = []
    for row in frappe.get_all(
        ENTRY,
        filters=filters,
        fields=[
            "name",
            "party_type",
            "party",
            "tax_withholding_category as category",
            "tax_rate",
            "taxable_amount",
            "withholding_amount",
            "withholding_date",
            "withholding_doctype",
            "withholding_name",
            "taxable_doctype",
            "taxable_name",
            "under_withheld_reason",
            "lower_deduction_certificate",
        ],
        order_by="withholding_date, withholding_name, idx",
    ):
        category = sections.get(row.category) or frappe._dict()
        row.section = cstr(category.section)
        row.description = category.category_name or row.category
        if (section and row.section != section) or row.under_withheld_reason == "Threshold Exemption":
            continue
        rows.append(row)
    return rows


def get_parties(entries):
    """{(Customer or Supplier, name): title, number and filer status} of whoever is in these entries."""
    names = defaultdict(set)
    for row in entries:
        names[row.party_type].add(row.party)
    parties = {}
    for doctype, wanted in names.items():
        if doctype not in TYPE_FIELDS:
            continue
        for row in frappe.get_all(
            doctype,
            filters={"name": ["in", list(wanted)]},
            fields=[
                "name",
                f"{doctype.lower()}_name as title",
                TYPE_FIELDS[doctype],
                FILER_FIELD,
                *NUMBER_FIELDS[doctype],
            ],
        ):
            row.tax_id = get_number_on_invoices(doctype, row)
            row.filer_status = row[FILER_FIELD]
            parties[doctype, row.name] = row
    return parties


def get_due_date(date):
    """Within seven days from the end of each week that ends on a Sunday, rule 43."""
    date = getdate(date)
    return add_days(date, 6 - date.weekday() + 7)


def get_statement_date(to_date):
    """When the statement about the quarter with this day is due, section 165."""
    to_date = getdate(to_date)
    month = (to_date.month - 1) // 3 * 3 + 4
    return getdate(f"{to_date.year + month // 13}-{(month - 1) % 12 + 1:02d}-20")


class Deposits:
    """The deposits of a Company, and which deductions each of them has paid.

    A deposit pays what was withheld in its period, the oldest first, until its amount is used up.
    What it was not enough for is open, so that nobody certifies a tax that FBR never got.
    """

    # A challan is in whole rupees.
    TOLERANCE = 1

    def __init__(self, company, from_date, to_date, without=None):
        self.company = company
        self.rows = self._load(getdate(from_date), getdate(to_date), without)
        self.paid = defaultdict(list)
        if self.rows:
            entries = get_entries(company, self.from_date, self.to_date)
            self.left = {entry.name: flt(entry.withholding_amount, 2) for entry in entries}
            # They come by date, so each deposit can go straight to its own.
            sections = defaultdict(list)
            for entry in entries:
                sections[entry.section].append(entry)
            for row in self.rows:
                rows = sections[row.section]
                start = bisect_left(rows, getdate(row.from_date), key=_get_date)
                self._pay(row, rows[start : bisect_right(rows, getdate(row.to_date), key=_get_date)])

    def _load(self, from_date, to_date, without):
        """Those with a day in this period. What a deposit has paid also depends on the rest of its
        own period, and on the deposits that share that one."""
        while True:
            rows = frappe.get_all(
                DEPOSIT,
                filters={
                    "company": self.company,
                    "from_date": ["<=", to_date],
                    "to_date": [">=", from_date],
                    "name": ["!=", without or ""],
                },
                fields=[
                    "name",
                    "section",
                    "from_date",
                    "to_date",
                    "party_type",
                    "party",
                    "cpr_no",
                    "deposited_on",
                    "bank",
                    "branch",
                    "amount",
                ],
                order_by="from_date, creation, name",
            )
            self.from_date = min([from_date, *(row.from_date for row in rows)])
            self.to_date = max([to_date, *(row.to_date for row in rows)])
            if (self.from_date, self.to_date) == (from_date, to_date):
                break
            from_date, to_date = self.from_date, self.to_date
        # The more a deposit is about, the later it comes: one for a single supplier is first.
        return sorted(rows, key=lambda row: (not row.party, row.to_date - row.from_date))

    def _pay(self, deposit, entries):
        entries = [entry for entry in entries if is_about(deposit, entry)]
        # What was given back needed no deposit.
        given_back = [entry for entry in entries if self.left[entry.name] < 0]
        for entry in given_back + [entry for entry in entries if self.left[entry.name] > 0]:
            due = self.left[entry.name]
            amount = min(due, flt(deposit.amount, 2))
            if 0 < due - amount < self.TOLERANCE:
                amount = due
            if amount:
                deposit.amount = max(flt(deposit.amount - amount, 2), 0)
                self.left[entry.name] = flt(due - amount, 2)
                self.paid[entry.name].append((deposit, amount))

    def get(self, entry):
        """[(deposit, amount)] that have paid this deduction."""
        return self.paid.get(entry.name) or []

    def get_open(self, entry):
        """How much of it was not deposited."""
        return flt(flt(entry.withholding_amount) - sum(amount for _deposit, amount in self.get(entry)), 2)


def _get_date(entry):
    return getdate(entry.withholding_date)


def is_about(deposit, entry):
    return (
        deposit.section == entry.section
        and getdate(deposit.from_date) <= entry.withholding_date <= getdate(deposit.to_date)
        and (not deposit.party or (deposit.party_type, deposit.party) == (entry.party_type, entry.party))
    )


@frappe.whitelist()
def get_open_deposit(company: str, from_date: str, to_date: str, section: str | None = None):
    """For a new deposit: {section, from_date, to_date, amount} of what has none yet. It ends before
    the next one, so that each deposit has a period of its own."""
    frappe.has_permission(DEPOSIT, "create", throw=True)
    frappe.has_permission("Company", "read", doc=company, throw=True)
    deposits, found = Deposits(company, from_date, to_date), None
    for entry in get_entries(company, from_date, to_date, section):
        if not entry.section or (found and entry.section != found.section):
            continue
        amount = deposits.get_open(entry)
        if not amount or (not found and amount < 0):
            if found and any(not deposit.party for deposit, _amount in deposits.get(entry)):
                break
            continue
        found = found or frappe._dict(section=entry.section, from_date=entry.withholding_date, amount=0.0)
        found.to_date = entry.withholding_date
        found.amount = flt(found.amount + amount, 2)
    return found


def get_problems(entry, party, deposits):
    """What to look at before this goes into the statement, in sentences."""
    problems = []
    if not entry.section:
        problems.append(_("Enter the section in the category {0}.").format(entry.category))
    if not party.get("tax_id"):
        problems.append(_("Enter the NTN or CNIC."))
    if entry.party_type == "Supplier" and is_person_as_company("Supplier", party):
        problems.append(_("A CNIC, but the Supplier Type is Company. Other rates apply to people."))
    if party.get("filer_status") == NON_FILER and not entry.lower_deduction_certificate:
        due_rate = get_rate(entry.category, get_group(entry.party_type, party), entry.withholding_date)
        if flt(entry.tax_rate) < due_rate:
            problems.append(_("A non-filer now. The rate for non-filers is {0}%.").format(f"{due_rate:g}"))
    if entry.section and flt(entry.withholding_amount) > 0:
        problems.extend(_get_deposit_problems(entry, deposits))
    return problems


def _get_deposit_problems(entry, deposits):
    due, paid, left = get_due_date(entry.withholding_date), deposits.get(entry), deposits.get_open(entry)
    due_text = frappe.format(due, "Date")
    if left > 0 and paid:
        return [_("The deposit is too low: {0} of this tax is missing.").format(f"{left:,.2f}")]
    if left > 0 and due < getdate():
        return [_("No deposit entered. It was due on {0}.").format(due_text)]
    last = max((getdate(deposit.deposited_on) for deposit, _amount in paid), default=due)
    if last > due:
        return [_("Deposited late: it was due on {0}.").format(due_text)]
    return []


# ============================================================
# CERTIFICATES, SECTION 164
# ============================================================


def fill_certificate(doc):
    """What was withheld from one supplier under one section, and with which challans it was deposited.

    Who creates many of them has looked up the deposits already: `doc.flags.fbr_deposits`."""
    doc.currency = frappe.get_cached_value("Company", doc.company, "default_currency")
    entries = get_entries(doc.company, doc.from_date, doc.to_date, doc.section, doc.party_type, doc.party)
    doc.set("details", [])
    for row in entries:
        # An advance was taxed before there was an invoice.
        doc.append(
            "details",
            {
                "date": row.withholding_date,
                "document_type": row.taxable_doctype or row.withholding_doctype,
                "document": row.taxable_name or row.withholding_name,
                "description": row.description,
                "taxable_amount": row.taxable_amount,
                "rate": row.tax_rate,
                "tax": row.withholding_amount,
                "currency": doc.currency,
            },
        )
    doc.taxable_amount = flt(sum(row.taxable_amount for row in entries), 2)
    doc.tax = flt(sum(row.withholding_amount for row in entries), 2)

    deposits = doc.flags.fbr_deposits or Deposits(doc.company, doc.from_date, doc.to_date)
    amounts, known = defaultdict(float), {}
    for row in entries:
        for deposit, amount in deposits.get(row):
            known[deposit.name] = deposit
            amounts[deposit.name] += amount
    doc.set("deposits", [])
    for name, deposit in known.items():
        if amount := flt(amounts[name], 2):
            doc.append(
                "deposits",
                {
                    "deposited_on": deposit.deposited_on,
                    "bank": deposit.bank,
                    "branch": deposit.branch,
                    "amount": amount,
                    "cpr_no": deposit.cpr_no,
                    "deposit": name,
                    "currency": doc.currency,
                },
            )
    doc.not_deposited = flt(doc.tax - sum(flt(row.amount) for row in doc.deposits), 2)

    fields = [f"{doc.party_type.lower()}_name as title", *NUMBER_FIELDS[doc.party_type]]
    party = frappe.db.get_value(doc.party_type, doc.party, fields, as_dict=True)
    doc.party_name = party.title
    doc.address = get_address(doc.party_type, doc.party).text
    numbers = get_numbers(doc.party_type, party)
    doc.ntn = next((number for number, kind in numbers.items() if kind == NTN), "")
    doc.cnic = next((format_cnic(number) for number, kind in numbers.items() if kind == CNIC), "")


def get_open_certificates(company, from_date, to_date, section=None, party_type=None, party=None):
    """What to certify in this period: ([wanted], [changed]).

    Wanted are {party_type, party, section, from_date, to_date} with tax that no certificate is about.
    Changed are the certificates from which something is missing, because it was entered later.
    """
    entries = defaultdict(list)
    for row in get_entries(company, from_date, to_date, section, party_type, party):
        if row.section and may_see_party(row.party_type, row.party):
            entries[row.party_type, row.party, row.section].append(row)
    certificates = defaultdict(list)
    for row in frappe.get_all(
        CERTIFICATE,
        filters=get_overlap(company, from_date, to_date),
        fields=["name", "party_type", "party", "party_name", "section", "from_date", "to_date", "tax"],
        order_by="from_date",
    ):
        certificates[row.party_type, row.party, row.section].append(row)

    wanted, changed = [], []
    for key, rows in entries.items():
        for start, end in _get_gaps(getdate(from_date), getdate(to_date), certificates[key]):
            tax = sum(flt(row.withholding_amount) for row in rows if start <= row.withholding_date <= end)
            if flt(tax, 2) > 0:
                wanted.append(
                    dict(
                        zip(
                            ("party_type", "party", "section", "from_date", "to_date"),
                            (*key, start, end),
                            strict=True,
                        )
                    )
                )
        for certificate in certificates[key]:
            if missing := _get_uncertified(certificate, rows):
                changed.append({**certificate, "documents": missing})
    return wanted, changed


def _get_gaps(from_date, to_date, certificates):
    """The parts of a period that none of these certificates is about, the oldest first."""
    gaps = []
    for certificate in certificates:
        if from_date < certificate.from_date:
            gaps.append((from_date, add_days(certificate.from_date, -1)))
        from_date = max(from_date, getdate(add_days(certificate.to_date, 1)))
    return [*gaps, (from_date, to_date)] if from_date <= to_date else gaps


def _get_uncertified(certificate, entries):
    """Documents of its period that a certificate does not have, or all of them if they are other sums.

    An advance is listed as the payment. Once ERPNext has settled it, its tax belongs to the invoice, and
    the certificate is still right. So the sum decides whether something is missing.
    """
    entries = [row for row in entries if certificate.from_date <= row.withholding_date <= certificate.to_date]
    if abs(sum(flt(row.withholding_amount) for row in entries) - flt(certificate.tax)) < 0.01:
        return []
    listed = set(
        frappe.get_all(
            "FBR Withholding Certificate Detail", filters={"parent": certificate.name}, pluck="document"
        )
    )
    documents = {
        row.taxable_name or row.withholding_name: {row.taxable_name, row.withholding_name} for row in entries
    }
    new = [name for name, names in documents.items() if not listed & names]
    # Or something was cancelled, or more was withheld on what is listed.
    return new or list(documents) or ["-"]


def may_see_party(doctype, name):
    """Whether a User Permission keeps this Customer or Supplier from the current user."""
    permissions = get_user_permissions(frappe.session.user).get(doctype)
    return not permissions or name in get_allowed_docs_for_doctype(permissions, ENTRY)


def get_overlap(company, from_date, to_date):
    """Filters for whatever has a day in common with this period."""
    return {
        "company": company,
        "docstatus": ["<", 2],
        "from_date": ["<=", getdate(to_date)],
        "to_date": [">=", getdate(from_date)],
    }


@frappe.whitelist(methods=["POST"])
def create_certificates(
    company: str,
    from_date: str,
    to_date: str,
    section: str | None = None,
    party_type: str | None = None,
    party: str | None = None,
):
    """Drafts for everybody from whom tax was withheld in this period."""
    frappe.has_permission(CERTIFICATE, "create", throw=True)
    frappe.has_permission("Company", "read", doc=company, throw=True)
    wanted, changed = get_open_certificates(company, from_date, to_date, section, party_type, party)
    created, deposits = [], Deposits(company, from_date, to_date) if wanted else None
    for values in wanted[:MAX_CERTIFICATES]:
        doc = frappe.get_doc({"doctype": CERTIFICATE, "company": company, **values})
        doc.flags.fbr_deposits = deposits
        created.append(doc.insert().name)
    return {"created": created, "left": len(wanted) - len(created), "changed": changed}


# ============================================================
# TAX THAT A CUSTOMER HAS WITHHELD
# ============================================================


@frappe.whitelist()
def get_accounts_for_withheld_tax(company: str):
    """For the dialog on a Payment Entry: where the tax goes that a customer has withheld."""
    frappe.has_permission("Payment Entry", "create", throw=True)
    frappe.has_permission("Company", "read", doc=company, throw=True)
    accounts = {}
    for key, name in (("income_tax", INCOME_TAX_ACCOUNT), ("sales_tax", SALES_TAX_ACCOUNT)):
        accounts[key] = frappe.db.get_value(
            "Account", {"company": company, "account_name": name, "is_group": 0, "disabled": 0}
        )
    return {**accounts, "cost_center": frappe.get_cached_value("Company", company, "cost_center")}
