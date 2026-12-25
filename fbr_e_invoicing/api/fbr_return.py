"""The sales tax return of a month: form STR-7 of the Sales Tax Rules as replaced by SRO 2271(I)/2026.

FBR takes returns on its portal only, and calculates them there. This works out the same rows from the
documents in ERPNext, so that people know beforehand what is still open, what the return should say, and
what has to be paid. What ERPNext cannot know is entered as an adjustment.
"""

from collections import defaultdict

import frappe
from frappe import _
from frappe.query_builder.functions import Count, Sum
from frappe.utils import cint, create_batch, flt, fmt_money

from fbr_e_invoicing.api.build_fbr_payload import get_in_sales_tax_mode, get_scenario_id
from fbr_e_invoicing.api.fbr_annex import get_supplier_type
from fbr_e_invoicing.api.fbr_customs import (
    DECLARATION,
    DECLARED_INVOICE,
    IMPORT,
    get_declarations_of,
    get_declared_items,
)
from fbr_e_invoicing.api.fbr_dashboard import RETURN, get_month_checks
from fbr_e_invoicing.api.fbr_purchase import (
    BATCH_SIZE,
    CANCELLED,
    MATCH_FIELD,
    NOT_IN_LIST,
    classify_input_tax,
    get_purchased_items,
    get_purchases,
)
from fbr_e_invoicing.api.fbr_status import SUPPORTED_DOCTYPES
from fbr_e_invoicing.api.fbr_tax import (
    EXTRA_TAX,
    FED,
    FURTHER_TAX,
    NOT_REPORTED,
    POS_FEE,
    SALES_TAX,
    SALES_TAX_WITHHELD,
    SERVICE_TAX,
    classify_output_tax,
    get_account,
    is_provincial,
)
from fbr_e_invoicing.api.fbr_taxpayer import NOT_REGISTERED
from fbr_e_invoicing.api.fbr_withheld_sales_tax import ACCOUNTS
from fbr_e_invoicing.fbr_e_invoicing.report.fbr_sales_tax_report.fbr_sales_tax_report import (
    SERVICES,
    get_data,
)
from fbr_e_invoicing.utils import is_live

GROSS, TAXABLE, TAX = COLUMNS = ("gross_value", "taxable_value", "sales_tax")
CREDITS, DEBITS, PAYABLE = ("Sales Tax Credits", "Sales Tax Debits", "Payable/Refundable")
# What the form has a white field for.
ONLY_GROSS, ONLY_TAX, WITHOUT_GROSS = (GROSS,), (TAX,), (TAXABLE, TAX)
# FBR's own words, which are not translated: on the portal they are in English as well.
ROWS = {
    CREDITS: (
        (
            "1",
            "100101",
            COLUMNS,
            "Domestic Purchases from Registered Persons (excluding fixed assets) (Annex-A & I)",
        ),
        (
            "1a",
            "100117",
            COLUMNS,
            "Input from Additional Sales Tax on electricity supplied to Steel Melters and Re-Rollers",
        ),
        ("2", "100102", ONLY_GROSS, "Domestic Purchases from Un-registered Persons (Annex-A & I)"),
        (
            "3",
            "100103",
            COLUMNS,
            "Imports excluding fixed assets (includes value addition tax on commercial imports) (Annex-B)",
        ),
        (
            "4",
            "100104",
            COLUMNS,
            "Capital Goods / Fixed Assets (Domestic Purchases & Imports) (Annex-A, I & B)",
        ),
        ("5", "100105", ONLY_TAX, "Input for the month = (1 + 1a + 3 + 4)"),
        ("6", "100106", ONLY_TAX, "Credit brought forward from previous tax period"),
        (
            "6a",
            "100109",
            ONLY_TAX,
            "Inadmissible input tax in terms of section 8(1)(m) for failure to provide CNIC / NTN of "
            "unregistered buyer",
        ),
        ("6b", "100114", ONLY_TAX, "Inadmissible input tax in terms of section 8B(6)"),
        ("6c", "100115", ONLY_TAX, "Reversal of inadmissible input tax as per row 6b"),
        (
            "7",
            "100107",
            ONLY_TAX,
            "Non creditable inputs (relating to exempt, non-taxed supplies of goods or services etc.)",
        ),
        (
            "7a",
            "100111",
            ONLY_TAX,
            "Inadmissible input tax credit in terms of section 7(2)(i) read with section 8(1)(l) and "
            "disallowance of reduction in output tax in respect of withholding of sales tax / Credit Notes",
        ),
        (
            "7b",
            "100112",
            ONLY_TAX,
            "Allowance of input tax credit and reduction of output tax out of previous return's row 7c",
        ),
        (
            "7c",
            "100113",
            ONLY_TAX,
            "Balance of earlier disallowed input tax credit and disallowed reduction of output tax "
            "through row 7a",
        ),
        ("8", "100108", ONLY_TAX, "Accumulated Credit = [5 + 6 + 7b + 6c - (6a + 6b + 7 + 7a)]"),
    ),
    DEBITS: (
        (
            "9",
            "100201",
            COLUMNS,
            "Total Goods or Services supplied locally (Including Reduced Rate Sales) (Annex-C & I)",
        ),
        ("10", "100202", COLUMNS, "Goods or services supplied locally (at Reduced Rates) (Annex-C & I)"),
        (
            "10a",
            "100206",
            COLUMNS,
            "Goods supplied locally under Eighth Schedule/Table-I on Sr. 78, 81 and 82",
        ),
        ("11", "100203", ONLY_GROSS, "Exports (Annex-D)"),
        ("12", "100227", ONLY_TAX, "Supply of Bricks (Fixed rates)"),
        (
            "14",
            "100217",
            WITHOUT_GROSS,
            "Gas supplied to CNG sector on fixed/notified value (Annex-C & I)",
        ),
        (
            "14a",
            "100218",
            ONLY_TAX,
            "Sales Tax portion of Sr. 14 collected at 17% of value as in section 2(46)(a) [adjustable "
            "against input tax]",
        ),
        (
            "14b",
            "100219",
            ONLY_TAX,
            "Remaining Sales Tax portion of Sr. 14 (non-adjustable against input) = (14 - 14a)",
        ),
        ("15", "100205", ONLY_TAX, "Output Tax = (9 + 14a + 19 + 20)"),
        ("16", "100210", ONLY_TAX, "Sales Tax deducted by withholding agent(s) (Annex-C & I)"),
        ("17", "100211", ONLY_TAX, "Accumulated Debit = (15 - 16)"),
        (
            "18",
            "100223",
            WITHOUT_GROSS,
            "Sales Tax u/s 3(9) on electricity supplied to Retailers (non-Adjustable)",
        ),
        ("19", "100209", ONLY_TAX, "Adjustment in respect of Steel Sector (Annex-C)"),
        ("20", "100208", ONLY_TAX, "Adjustment in respect of Ship breaking units (Annex-C)"),
        (
            "21",
            "100228",
            WITHOUT_GROSS,
            "Purchase of ginned cotton covered under SRO 1087(I)/2019 (Annex-A)",
        ),
        ("22", "100213", ONLY_TAX, "Sales Tax withheld as withholding agent (Annex-A & I)"),
        (
            "23",
            "100214",
            ONLY_TAX,
            "Sales Tax Arrears including Principal, Default Surcharge & Penalty (Annex-G)",
        ),
        (
            "23a",
            "100221",
            ONLY_TAX,
            "Further Tax charged on supplies made to Un-Registered Person (Annex-C & I)",
        ),
        (
            "23b",
            "100222",
            ONLY_TAX,
            "Extra Tax collected under SRO 1222(I)/2021 on sale of Electricity & Gas (Annex-C & I)",
        ),
        (
            "23c",
            "100229",
            ONLY_TAX,
            "Additional Sales Tax on electricity supplied to Steel Melters and Re-Rollers",
        ),
    ),
    PAYABLE: (
        (
            "25",
            "100302",
            ONLY_TAX,
            "Admissible Credit, limited by section 8B(1) unless excluded under SRO 1190(I)/2019",
        ),
        ("26", "100303", ONLY_TAX, "Excess Unadjusted Credit"),
        ("27", "100304", ONLY_TAX, "Credit Carried forward on account of Value Addition Tax (Annex-F)"),
        ("28", "100305", ONLY_TAX, "Unadjusted Credit Available for the purpose of refund = (26 - 27)"),
        ("29", "100306", ONLY_TAX, "Refund Claimed"),
        (
            "30",
            "100309",
            ONLY_TAX,
            "Credit to be carried forward [if 28 > 29, then [(28 - 29) + 27]; otherwise 27]",
        ),
        ("31", "100310", ONLY_TAX, "Federal Excise Duty (FED) Drawback (Annex-E)"),
        (
            "32",
            "100401",
            ONLY_TAX,
            "Sales Tax Payable [if 17 > 25 then (17 - 25); otherwise zero] + [10a + 12 + 14b + 18 + 21 + "
            "22 + 23 + 23a + 23b + 23c]",
        ),
        ("33", "100408", ONLY_TAX, "Federal Excise Duty (FED) Payable (Annex-E)"),
        ("34", "100403", ONLY_TAX, "Petroleum Levy (PL) Payable (Annex-L)"),
        ("34a", "100417", ONLY_TAX, "Climate Support Levy (Annex-L)"),
        ("34b", "100418", ONLY_TAX, "NEV Adoption Levy"),
        ("35", "100404", ONLY_TAX, "Total amount to be paid = (32 + 33 + 34 + 34a + 34b)"),
        ("35a", "100402", ONLY_TAX, "POS Service Fee under SRO 1006(I)/2021 (Annex-C)"),
        (
            "36",
            "100405",
            ONLY_TAX,
            "Tax paid on normal/previous return (applicable in case of revised return)",
        ),
        ("37", "100406", ONLY_TAX, "Balance Tax Payable / (Refundable) = (35 - 36)"),
    ),
}
DESCRIPTIONS = {row: text for rows in ROWS.values() for row, _code, _columns, text in rows}
# These follow from others, or have a field of their own.
CALCULATED = {"5", "6", "7c", "8", "14b", "15", "17", "25", "26", "28", "29", "30", "32", "35", "36", "37"}
# The rows whose total an adjustment can change.
ADJUSTABLE = [row for rows in ROWS.values() for row, *_details in rows if row not in CALCULATED]

REDUCED_RATE = {"SN005", "SN028"}
EXEMPT = "SN006"
# FBR calculates the tax on these sales in its own way, in a row of their own.
ROWS_OF_SCENARIOS = {"SN003": "19", "SN004": "20", "SN013": "18", "SN014": "14"}

WITHHELD_FROM_SUPPLIERS = "Withheld from Suppliers"
INVOICES = ("Sales Invoice", "POS Invoice", "Purchase Invoice")


# ============================================================
# THE ROWS
# ============================================================


def calculate_return(doc):
    """Fill the rows, the totals and what to check of an FBR Sales Tax Return."""
    rows = defaultdict(lambda: dict.fromkeys(COLUMNS, 0.0))
    notes = []

    def add(row, value, tax=0.0):
        rows[row][GROSS] += value
        rows[row][TAXABLE] += value if tax else 0.0
        rows[row][TAX] += tax

    purchases = get_purchases(doc.company, doc.from_date, doc.to_date, ignore_permissions=True)
    _add_purchases(doc, purchases, add, notes)
    _add_imports(doc, add, notes)
    _add_sales(doc, add, notes)
    _add_ledger(doc, add, notes)
    add("35a", 0, get_pos_fees(doc.company, doc.from_date, doc.to_date))
    for line in doc.get("adjustments") or []:
        add(line.row, flt(line.value), flt(line.amount))
    tax = {row: flt(rows[row][TAX], 2) for rows_ in ROWS.values() for row, *_details in rows_}
    apply_formulas(doc, tax)
    if tax["35a"]:
        notes.append(
            _(
                "Row {0} is not part of the balance in row {1}: {2} of POS service fee is paid on its own."
            ).format("35a", 37, _get_formatter(doc)(tax["35a"]))
        )

    doc.set("lines", [])
    for section, rows_ in ROWS.items():
        for row, code, columns, description in rows_:
            values = {**rows[row], TAX: tax[row]}
            doc.append(
                "lines",
                {
                    "section": section,
                    "row": row,
                    "code": code,
                    "description": description,
                    **{column: flt(values[column], 2) for column in columns},
                },
            )
    doc.output_tax, doc.admissible_credit = tax["15"], min(tax["25"], tax["17"])
    doc.sales_tax_payable, doc.balance_payable = tax["32"], tax["37"]
    doc.credit_carried_forward = tax["30"]
    checks = (
        get_month_checks(doc.company, doc.from_date, doc.to_date, purchases) if is_live(doc.company) else []
    )
    # What is wrong with FBR's list or the closing comes first: it changes the figures.
    doc.to_check = "\n".join([*(row["text"] for row in checks if row["state"] != "done"), *notes])


def apply_formulas(doc, tax):
    """The rows that follow from others. `tax`: {row: amount in the last column}"""
    previous = get_previous(doc)
    tax["5"] = tax["1"] + tax["1a"] + tax["3"] + tax["4"]
    tax["6"] = flt(doc.credit_brought_forward)
    tax["7c"] = flt(previous and get_amount(previous.name, "7c")) + tax["7a"] - tax["7b"]
    tax["8"] = tax["5"] + tax["6"] + tax["7b"] + tax["6c"] - tax["6a"] - tax["6b"] - tax["7"] - tax["7a"]
    tax["14b"] = tax["14"] - tax["14a"]
    tax["15"] = tax["9"] + tax["14a"] + tax["19"] + tax["20"]
    tax["17"] = tax["15"] - tax["16"]
    if cint(doc.no_input_tax_limit):
        tax["25"] = tax["8"]
    else:
        limit, others = flt(tax["15"] * flt(doc.input_tax_limit) / 100, 2), tax["8"] - tax["4"]
        tax["25"] = min(others, limit, tax["17"]) + (tax["4"] if others < limit else 0)
    # On the form this is 8 - 25, also if there is less tax to set the credit off against. The rest of
    # it would be lost then, so here it stays.
    tax["26"] = tax["8"] - min(tax["25"], tax["17"])
    tax["28"] = tax["26"] - tax["27"]
    tax["29"] = flt(doc.refund_claimed)
    tax["30"] = max(tax["28"] - tax["29"], 0) + tax["27"]
    tax["32"] = max(tax["17"] - tax["25"], 0) + sum(
        tax[row] for row in ("10a", "12", "14b", "18", "21", "22", "23", "23a", "23b", "23c")
    )
    tax["35"] = tax["32"] + tax["33"] + tax["34"] + tax["34a"] + tax["34b"]
    tax["36"] = flt(doc.already_paid)
    tax["37"] = tax["35"] - tax["36"]
    for row, amount in tax.items():
        tax[row] = flt(amount, 2)


def get_previous(doc):
    """The last return before this one."""
    return frappe.db.get_value(
        RETURN,
        {"company": doc.company, "docstatus": 1, "from_date": ["<", doc.from_date]},
        ["name", "to_date", "credit_carried_forward"],
        order_by="from_date desc",
        as_dict=True,
    )


def get_amount(name, row):
    return flt(frappe.db.get_value("FBR Sales Tax Return Line", {"parent": name, "row": row}, TAX))


def _add_purchases(doc, purchases, add, notes):
    on_services, not_registered, not_found = 0.0, 0.0, 0.0
    # The tax on these was paid at the customs, and the declaration has it.
    declared = get_declarations_of("Purchase Invoice", [row.name for row in purchases if row.imported])
    if taxed := [row.name for row in purchases if row.name in declared and row.sales_tax]:
        notes.append(
            _("Left out, because their Goods Declaration has the sales tax as well: {0}.").format(
                ", ".join(taxed)
            )
        )
    purchases = [row for row in purchases if row.name not in declared]
    for batch in create_batch(purchases, BATCH_SIZE):
        items = get_purchased_items([row.name for row in batch])
        for invoice in batch:
            add("22", 0, invoice.sales_tax_withheld)
            claimed = 0.0
            for item in items[invoice.name]:
                sale_type = item.item_code and frappe.get_cached_value(
                    "Item", item.item_code, "custom_sale_type"
                )
                tax = item.sales_tax + get_in_sales_tax_mode(sale_type, item.fed)
                if item.service_tax and cint(doc.claim_service_tax):
                    tax += item.service_tax
                elif item.service_tax:
                    on_services += item.service_tax
                    if not tax:
                        continue
                if invoice.taxpayer_status == NOT_REGISTERED and not invoice.imported:
                    not_registered += tax
                    tax = 0.0
                registered = get_supplier_type(invoice, tax) == "Registered"
                row = "3" if invoice.imported else "1" if registered else "2"
                add("4" if cint(item.is_fixed_asset) else row, flt(item.base_net_amount), tax)
                claimed += tax
            if invoice[MATCH_FIELD] in (NOT_IN_LIST, CANCELLED):
                not_found += claimed
    # Section 8(1)(l): what the supplier has not declared.
    add("7a", 0, not_found)

    money = _get_formatter(doc)
    if abs(not_found) >= 1:
        notes.append(
            _("Row 7a has the input tax of purchases that FBR's list does not have: {0}.").format(
                money(not_found)
            )
        )
    if abs(not_registered) >= 1:
        notes.append(
            _("Not claimed: {0} from suppliers who are not registered for sales tax.").format(
                money(not_registered)
            )
        )
    if abs(on_services) >= 1:
        notes.append(
            _(
                "Not claimed: {0} of provincial sales tax on services. Section 2(14)(d) of the Sales Tax Act "
                "allows it, except for the services that FBR has excluded. Tick {1} if it applies to you."
            ).format(money(on_services), _("Claim Sales Tax on Services"))
        )


def _add_imports(doc, add, notes):
    """Annex-B. The value has the duties in it, section 2(46) of the Sales Tax Act."""
    value_addition_tax = 0.0
    rows = get_declared_items(doc.company, doc.from_date, doc.to_date, IMPORT, ignore_permissions=True)
    for row in rows:
        value_addition_tax += flt(row.additional_sales_tax)
        add(
            "4" if cint(row.is_fixed_asset) else "3",
            flt(row.taxable_value),
            flt(row.sales_tax) + flt(row.additional_sales_tax),
        )
    declared = {row.declaration for row in rows}
    if open_ := sorted(declared - _get_booked_declarations(doc)):
        notes.append(
            _(
                "The books do not have what was paid at the customs, their Journal Entry is missing: {0}."
            ).format(", ".join(open_))
        )
    if value_addition_tax and flt(doc.refund_claimed):
        notes.append(
            _(
                "{0} of the input tax is value addition tax on imports, which FBR does not refund. Enter what is "
                "left of it as an adjustment in row {1}."
            ).format(_get_formatter(doc)(value_addition_tax), 27)
        )


def _add_sales(doc, add, notes):
    filters = frappe._dict(company=doc.company, from_date=doc.from_date, to_date=doc.to_date)
    on_services, exempt, unnamed, total = 0.0, 0.0, 0.0, 0.0
    special = defaultdict(float)
    for row in get_data(filters, ignore_permissions=True):
        if row.sales_tax_on == SERVICES:
            on_services += row.service_tax
            continue
        in_mode = get_in_sales_tax_mode(row.sale_type, row.fed)
        tax, scenario = row.sales_tax + in_mode, get_scenario_id(row.sale_type)
        add("23a", 0, row.further_tax)
        add("23b", 0, row.extra_tax)
        add("33", 0, row.fed - in_mode)
        total += row.value
        if row.abroad and not tax:
            add("11", row.value)
            continue
        add("9", row.value, tax)
        if not (row.is_till_sale or row.buyer_tax_id or row.registration == "Registered"):
            unnamed += row.value
        if scenario in REDUCED_RATE:
            add("10", row.value, tax)
        elif scenario == EXEMPT:
            exempt += row.value
        elif scenario in ROWS_OF_SCENARIOS:
            special[ROWS_OF_SCENARIOS[scenario]] += tax

    money = _get_formatter(doc)
    if abs(on_services) >= 1:
        notes.append(
            _("Not in this return: {0} of sales tax on services, which is declared to the province.").format(
                money(on_services)
            )
        )
    if exempt > 0 and total > 0:
        notes.append(
            _(
                "{0}% of the sales are exempt. Input tax that belongs to them cannot be claimed, rule 25 of "
                "the Sales Tax Rules: enter it as an adjustment in row {1}."
            ).format(f"{100 * exempt / total:.1f}", 7)
        )
    if unnamed > 0 and total > 0:
        notes.append(
            _(
                "{0}% of the sales went to unregistered customers whose CNIC or NTN is not known. For a "
                "manufacturer or importer who sells to distributors that way, the input tax that belongs to it "
                "is not admissible, section 8(1)(m): enter it as an adjustment in row {1}."
            ).format(f"{100 * unnamed / total:.1f}", "6a")
        )
    for row, amount in special.items():
        notes.append(
            _(
                "Row 9 has {0} of sales tax that FBR calculates in its own way in row {1}. Move it with two "
                "adjustments."
            ).format(money(amount), row)
        )


def get_pos_fees(company, from_date, to_date):
    """What integrated retailers have collected for FBR with the invoices of the period."""
    total = 0.0
    for doctype in SUPPORTED_DOCTYPES:
        invoice, tax = frappe.qb.DocType(doctype), frappe.qb.DocType("Sales Taxes and Charges")
        query = (
            frappe.qb.from_(tax)
            .join(invoice)
            .on(invoice.name == tax.parent)
            .select(tax.account_head, Sum(tax.base_tax_amount_after_discount_amount))
            .where((tax.parenttype == doctype) & (invoice.company == company) & (invoice.docstatus == 1))
            .where(invoice.posting_date[from_date:to_date])
            .groupby(tax.account_head)
        )
        if doctype == "Sales Invoice":
            # It has the fees of the POS Invoices that it sums up once more.
            query = query.where(invoice.is_consolidated == 0)
        total += sum(
            flt(amount) for account, amount in query.run() if classify_output_tax(account) == POS_FEE
        )
    return flt(total, 2)


def _get_formatter(doc):
    return lambda amount: fmt_money(flt(amount, 2), currency=doc.currency)


# ============================================================
# THE GENERAL LEDGER
# ============================================================


def get_tax_accounts(company):
    """{account: what is booked there}, for the accounts of the balance sheet."""
    own = {
        frappe.get_cached_value("Company", company, fieldname) or "": WITHHELD_FROM_SUPPLIERS
        for fieldname, _name in ACCOUNTS.values()
    }
    accounts = {}
    for account in frappe.get_all(
        "Account",
        filters={"company": company, "is_group": 0, "root_type": ["in", ["Asset", "Liability"]]},
        order_by="name",
        pluck="name",
    ):
        kind = own.get(account) or classify_output_tax(account)
        if kind == NOT_REPORTED:
            # The accounts for input tax only.
            kind = classify_input_tax(account)
        if kind == SALES_TAX_WITHHELD:
            row = get_account(account)
            if row.root_type == "Liability" and "supplier" in row.account_name.casefold():
                kind = WITHHELD_FROM_SUPPLIERS
            elif is_provincial(row.account_name):
                kind = SERVICE_TAX
        if kind and kind != NOT_REPORTED:
            accounts[account] = kind
    return accounts


def get_movements(doc, accounts):
    """[{account, voucher_type, amount}] of the month: debit minus credit, without the entries that book
    a return. Those that book a Goods Declaration have its name as their type."""
    entry = frappe.qb.DocType("GL Entry")
    if not accounts:
        return []
    query = (
        frappe.qb.from_(entry)
        .select(entry.account, entry.voucher_type, (Sum(entry.debit) - Sum(entry.credit)).as_("amount"))
        .where((entry.company == doc.company) & (entry.is_cancelled == 0) & (entry.is_opening != "Yes"))
        .where(entry.posting_date[doc.from_date : doc.to_date] & entry.account.isin(list(accounts)))
        .groupby(entry.account, entry.voucher_type)
    )
    of_returns = _get_entries_of_returns(doc.company)
    of_declarations = list(_get_entries_of_declarations(doc))
    movements = []
    if of_declarations:
        movements = query.where(entry.voucher_no.isin(of_declarations)).run(as_dict=True)
        for row in movements:
            row.voucher_type = DECLARATION
    if others := [*(of_returns or []), *of_declarations]:
        query = query.where(entry.voucher_no.notin(others))
    return movements + query.run(as_dict=True)


def _get_entries_of_returns(company):
    returns = frappe.get_all(RETURN, filters={"company": company}, pluck="name")
    return returns and frappe.get_all(
        "Journal Entry", filters={"company": company, "cheque_no": ["in", returns]}, pluck="name"
    )


def _get_entries_of_declarations(doc):
    """{Journal Entry: Goods Declaration} of the month."""
    entry, declaration = frappe.qb.DocType("Journal Entry"), frappe.qb.DocType(DECLARATION)
    return dict(
        frappe.qb.from_(entry)
        .join(declaration)
        .on(declaration.name == entry.cheque_no)
        .select(entry.name, declaration.name)
        .where((entry.company == doc.company) & (entry.docstatus == 1))
        .where(entry.posting_date[doc.from_date : doc.to_date])
        .run()
    )


def _get_booked_declarations(doc):
    return set(_get_entries_of_declarations(doc).values())


def _add_ledger(doc, add, notes):
    accounts = get_tax_accounts(doc.company)
    others = 0.0
    for row in get_movements(doc, accounts):
        kind = accounts[row.account]
        if kind == SALES_TAX_WITHHELD:
            # Customers withhold when they pay. A Journal Entry can book it as well.
            add("16", 0, flt(row.amount))
        elif (
            kind == SALES_TAX
            and row.voucher_type not in ("Sales Invoice", "Purchase Invoice", DECLARATION)
            # What is paid to FBR is no tax of this month.
            and row.account != doc.payable_account
        ):
            others += flt(row.amount)
    if abs(others) >= 1:
        notes.append(
            _(
                "Other documents than invoices have changed the sales tax accounts by {0} in this month. "
                "If a part of it is tax on purchases or sales, enter it as an adjustment. For imports, enter an "
                "FBR Goods Declaration instead."
            ).format(_get_formatter(doc)(others))
        )


def get_fingerprint(doc):
    """Changes as soon as an invoice or a declaration of the month is added or cancelled."""
    parts = []
    for doctype in INVOICES:
        table = frappe.qb.DocType(doctype)
        parts += (
            frappe.qb.from_(table)
            .select(
                Count(table.name),
                Sum(table.base_net_total),
                Sum(table.base_total_taxes_and_charges),
            )
            .where((table.company == doc.company) & (table.docstatus == 1))
            .where(table.posting_date[doc.from_date : doc.to_date])
        ).run()[0]
    table = frappe.qb.DocType(DECLARATION)
    count, paid = (
        frappe.qb.from_(table)
        .select(Count(table.name), Sum(table.total_paid))
        .where((table.company == doc.company) & (table.docstatus == 1) & (table.direction == IMPORT))
        .where(table.posting_date[doc.from_date : doc.to_date])
    ).run()[0]
    if count:
        # Returns from before there were declarations stay as they are.
        parts += [count, paid]
    if exported := _count_declared_sales(doc):
        parts.append(exported)
    return " ".join(f"{flt(part):.2f}" for part in parts)


def _count_declared_sales(doc):
    """The sales of the month that a declaration proves to be exports."""
    declaration, declared = frappe.qb.DocType(DECLARATION), frappe.qb.DocType(DECLARED_INVOICE)
    invoice = frappe.qb.DocType("Sales Invoice")
    return (
        frappe.qb.from_(declared)
        .join(declaration)
        .on(declaration.name == declared.parent)
        .join(invoice)
        .on(invoice.name == declared.invoice)
        .select(Count(invoice.name))
        .where((declaration.docstatus == 1) & (declared.invoice_type == "Sales Invoice"))
        .where((invoice.company == doc.company) & (invoice.docstatus == 1))
        .where(invoice.posting_date[doc.from_date : doc.to_date])
    ).run()[0][0]


# ============================================================
# BOOKING IT
# ============================================================


@frappe.whitelist()
def make_journal_entry(source_name: str, target_doc: str | None = None):
    """Draft that moves what the return is about from the tax accounts to what is owed to FBR. Credit that
    is carried forward stays where it is."""
    doc = frappe.get_doc(RETURN, source_name)
    doc.check_permission("read")
    frappe.has_permission("Journal Entry", "create", throw=True)
    if doc.docstatus != 1:
        frappe.throw(_("Submit the return first."))
    if existing := get_journal_entry(doc.name):
        frappe.throw(
            _("The return is booked already: {0}").format(
                frappe.utils.get_link_to_form("Journal Entry", existing)
            )
        )

    entry = frappe.new_doc("Journal Entry")
    entry.update(
        {
            "company": doc.company,
            "posting_date": doc.to_date,
            # Shows which return it is about, and keeps it out of the figures of the month.
            "cheque_no": doc.name,
            "cheque_date": doc.to_date,
            "user_remark": f"{doc.get_heading()}, {doc.get_period_text()}",
        }
    )
    for account, amount in get_booking(doc):
        entry.append(
            "accounts",
            {
                "account": account,
                "debit_in_account_currency": max(amount, 0),
                "credit_in_account_currency": max(-amount, 0),
            },
        )
    if not entry.accounts:
        frappe.throw(_("There is nothing to book."))
    return entry


def get_booking(doc):
    """[(account, debit minus credit)]. The last account is None if something is left without one."""
    accounts = get_tax_accounts(doc.company)
    booking, inputs = defaultdict(float), defaultdict(float)
    for row in get_movements(doc, accounts):
        kind, amount = accounts[row.account], flt(row.amount)
        if row.voucher_type in ("Purchase Invoice", DECLARATION) and (
            kind == SALES_TAX or (kind == SERVICE_TAX and cint(doc.claim_service_tax))
        ):
            inputs[row.account] += amount
        elif (
            kind == SALES_TAX_WITHHELD
            or (row.voucher_type == "Sales Invoice" and kind in (SALES_TAX, FURTHER_TAX, EXTRA_TAX, FED))
            or (row.voucher_type == "Purchase Invoice" and kind == WITHHELD_FROM_SUPPLIERS)
        ):
            booking[row.account] -= amount
    left = flt(doc.admissible_credit)
    for account, amount in sorted(inputs.items(), key=lambda row: -row[1]):
        used = min(max(amount, 0), left)
        booking[account] -= used
        left -= used
    if left > 0 and inputs:
        # The credit of earlier months is on the same accounts.
        booking[max(inputs, key=inputs.get)] -= left
    payable = flt(doc.balance_payable) + flt(doc.already_paid)
    if doc.payable_account and payable > 0:
        booking[doc.payable_account] -= payable
    rows = [(account, flt(amount, 2)) for account, amount in booking.items() if flt(amount, 2)]
    if difference := flt(sum(amount for _account, amount in rows), 2):
        rows.append((None, -difference))
    return rows


def get_journal_entry(name):
    return frappe.db.get_value("Journal Entry", {"cheque_no": name, "docstatus": ["<", 2]})
