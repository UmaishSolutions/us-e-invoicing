"""Sales tax that a Company keeps back from its suppliers: section 3(7) and the Eleventh Schedule of the
Sales Tax Act, and chapter XIV-D of the Sales Tax Rules.

Who buys taxable goods from somebody who is not an active taxpayer keeps 5% of their value back and
pays it to FBR with the return of the same month. It is not input tax. For a few kinds of goods, and for
advertisements, it is a part of the sales tax instead: that has to be chosen on the invoice.

The amount is a deduction in the taxes of the Purchase Invoice. It is calculated again whenever
ERPNext calculates the invoice, because it follows from the rows and the other taxes.

Frappe loads this file with every Purchase Invoice, so the rest of the app is imported later.
"""

from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import cint, cstr, flt

COMPANY_FIELD = "custom_fbr_withhold_sales_tax"
# On the Purchase Invoice: what somebody has chosen, and what was done.
CHOICE_FIELD, RULE_FIELD = "custom_fbr_sales_tax_withholding", "custom_fbr_sales_tax_withheld_as"
# Marks the row in the taxes.
ROW_FIELD = "custom_fbr_withheld_row"

NOTHING, OF_VALUE = "Nothing", "5% of the Value"
VALUE_RATE = 5
# How much of the sales tax on the invoice.
SHARES = {
    "Whole Sales Tax": 1,
    "80% of the Sales Tax": 0.8,
    "1/5 of the Sales Tax": 0.2,
    "1/10 of the Sales Tax": 0.1,
}
# The Schedule leaves out electricity, gas, petroleum products, ghee and cooking oil,
# telecommunication and 3rd Schedule goods. Exempt goods are no taxable supply.
EXEMPT_SALE_TYPES = {
    "3rd Schedule Goods",
    "3rd Schedule Goods - End Consumer",
    "CNG Sales",
    "Electricity Supply to Retailers",
    "Exempt goods",
    "Gas to CNG stations",
    "Petroleum Products",
    "Processing/Conversion of Goods",
    "Services",
    "Services (FED in ST Mode)",
    "Telecommunication services",
    "Toll Manufacturing",
}
EXEMPT_HEADINGS = (
    *(str(heading) for heading in range(1507, 1518)),
    "2710",
    "2711",
    "2716",
)
# In Pakistan's customs tariff the services come after the goods.
LAST_CHAPTER_OF_GOODS = 97

# The account of each kind of tax on the Company, and the one that this app creates for it.
ACCOUNTS = {
    "Sales Tax": ("custom_fbr_sales_tax_withheld_account", "Sales Tax Withheld from Suppliers"),
    "Sales Tax on Services": (
        "custom_fbr_service_tax_withheld_account",
        "Sales Tax on Services Withheld from Suppliers",
    ),
}
FULLY_PAID = 1  # rupee


def is_used(company):
    return bool(company and cint(frappe.get_cached_value("Company", company, COMPANY_FIELD)))


# ============================================================
# ON THE PURCHASE INVOICE
# ============================================================


class WithheldSalesTax:
    """Extends Purchase Invoice, see `extend_doctype_class` in hooks.py."""

    def calculate_taxes_and_totals(self):
        rows = [row for row in self.get("taxes") or [] if cint(row.get(ROW_FIELD))]
        if not rows and not is_used(self.company):
            super().calculate_taxes_and_totals()
            return self._keep_out_of_income_tax()

        kept_back = sum(flt(row.tax_amount) for row in rows)
        for row in rows:
            self.remove(row)
        super().calculate_taxes_and_totals()
        to_pay = get_total(self)
        rule = get_rule(self)
        amounts = get_amounts(self, rule)
        self.set(RULE_FIELD, rule if amounts else None)
        if not amounts:
            self._keep_out_of_income_tax()
            return self._pay_in_full_again(to_pay - kept_back)

        for kind, amount in amounts.items():
            _add_row(self, kind, amount, rule, rows)
        self._calculate_with_rows()
        self._pay_in_full_again(to_pay, to_pay - kept_back)

    def _calculate_with_rows(self):
        # A percentage off the grand total is meant for the whole supply, and was found above.
        percentage = self.get("additional_discount_percentage")
        self.additional_discount_percentage = 0
        try:
            super().calculate_taxes_and_totals()
        finally:
            self.additional_discount_percentage = percentage
        self._keep_out_of_income_tax()

    def _keep_out_of_income_tax(self):
        """The deduction lowers neither the base of income tax nor the taxes of the single rows. That goes
        for one that somebody has entered as well."""
        details = self.get("_item_wise_tax_details") or []
        kept = [row for row in details if not (row.get("tax") and _is_withheld(row.get("tax")))]
        if len(kept) < len(details):
            self._item_wise_tax_details = kept

    def _pay_in_full_again(self, *former_totals):
        """An invoice that is paid at once has to be paid without what is kept back."""
        if not cint(self.get("is_paid")):
            return
        paid, total = flt(self.paid_amount) + flt(self.write_off_amount), get_total(self)
        if abs(paid - total) < 0.01 or not any(abs(paid - former) < FULLY_PAID for former in former_totals):
            return
        self.paid_amount = flt(total - flt(self.write_off_amount), self.precision("paid_amount"))
        self.base_paid_amount = flt(
            self.paid_amount * flt(self.conversion_rate or 1), self.precision("base_paid_amount")
        )
        self._calculate_with_rows()


def _is_withheld(tax):
    return cint(tax.get(ROW_FIELD)) or (
        tax.get("add_deduct_tax") == "Deduct" and _get_kind(tax.account_head) == "Sales Tax Withheld"
    )


def get_total(doc):
    return flt(doc.get("rounded_total") or doc.get("grand_total"))


def _add_row(doc, kind, amount, rule, former_rows):
    fieldname, account_name = ACCOUNTS[kind]
    account = frappe.get_cached_value("Company", doc.company, fieldname)
    if not account:
        frappe.throw(
            _("On the FBR tab of Company {0}, choose the account for {1}.").format(
                frappe.bold(doc.company), frappe.bold(_(account_name))
            ),
            title=_("Sales Tax Withheld"),
        )
    row = next((row for row in former_rows if row.account_head == account), None)
    if row:
        row.idx = None
    row = doc.append("taxes", row or {"account_head": account})
    row.update(
        {
            ROW_FIELD: 1,
            "category": "Total",
            "add_deduct_tax": "Deduct",
            "charge_type": "Actual",
            "description": _("Sales tax withheld: {0}").format(_(rule)),
            "cost_center": row.cost_center
            or doc.cost_center
            or frappe.get_cached_value("Company", doc.company, "cost_center"),
            "rate": 0,
            "tax_amount": flt(amount, row.precision("tax_amount")),
        }
    )


def get_rule(doc):
    """How much is kept back: one of the options of the field."""
    choice = cstr(doc.get(CHOICE_FIELD))
    if doc.get("is_opening") == "Yes" or doc.get("is_internal_supplier"):
        return NOTHING
    if cint(doc.get("is_return")) and doc.get("return_against"):
        # What was kept back goes back in the same proportion.
        return cstr(_get_original(doc, RULE_FIELD)) or NOTHING
    if not is_used(doc.company):
        return NOTHING
    return choice or (OF_VALUE if is_inactive(get_supplier(doc.supplier)) else NOTHING)


def _get_original(doc, fieldname):
    """From the invoice that this one is a return against."""
    if not (cint(doc.get("is_return")) and doc.get("return_against")):
        return None
    return frappe.db.get_value("Purchase Invoice", doc.return_against, fieldname)


def get_amounts(doc, rule):
    """{kind of tax: amount} to keep back, in the currency of the invoice."""
    amounts = defaultdict(float)
    if rule == OF_VALUE:
        goods = [
            item
            for item in doc.items
            if is_taxable_good(item.item_code, item.get("custom_fbr_purchase_type"))
        ]
        # Somebody who chooses it knows better what the rows are about. A return has no choice of its own.
        choice = doc.get(CHOICE_FIELD) or _get_original(doc, CHOICE_FIELD)
        if not goods and choice == OF_VALUE:
            goods = doc.items
        amounts["Sales Tax"] = sum(flt(item.net_amount) for item in goods) * VALUE_RATE / 100
    elif rule in SHARES:
        for tax in doc.get("taxes") or []:
            if tax.category == "Valuation" or tax.add_deduct_tax == "Deduct":
                continue
            if (kind := _get_kind(tax.account_head)) in ACCOUNTS:
                amounts[kind] += flt(tax.tax_amount_after_discount_amount) * SHARES[rule]
    amounts = {kind: flt(amount, 2) for kind, amount in amounts.items()}
    return {kind: amount for kind, amount in amounts.items() if amount}


def _get_kind(account):
    """The kind of a tax, also if it is booked as a cost."""
    from fbr_e_invoicing.api.fbr_tax import get_account, get_bucket_by_name

    row = get_account(account)
    return row.custom_fbr_tax_type or get_bucket_by_name(row.account_name, row.account_type)


def get_supplier(name):
    from fbr_e_invoicing.api.fbr_taxpayer import PARTY_FIELDS

    return frappe.db.get_value("Supplier", name, PARTY_FIELDS["Supplier"], as_dict=True) or frappe._dict()


def is_inactive(supplier):
    """Known not to be on FBR's Active Taxpayers List. Nobody is on it without a number."""
    from fbr_e_invoicing.api.fbr_taxpayer import ACTIVE, STATUS_FIELD, get_numbers

    if supplier.get("country") not in (None, "", "Pakistan"):
        return False
    if status := supplier.get(STATUS_FIELD):
        return status != ACTIVE
    return not get_numbers("Supplier", supplier)


def is_taxable_good(item_code, purchase_type=None):
    """`purchase_type`: what the row says, if it says something else than the Item."""
    if not item_code:
        return False
    item = frappe.get_cached_value(
        "Item",
        item_code,
        ["custom_hs_code", "custom_sale_type", "is_stock_item", "is_fixed_asset"],
        as_dict=True,
    )
    if not item or (purchase_type or item.custom_sale_type) in EXEMPT_SALE_TYPES:
        return False
    hs_code = cstr(item.custom_hs_code)
    if hs_code.startswith(EXEMPT_HEADINGS):
        return False
    chapter = cint(hs_code[:2])
    return (
        chapter <= LAST_CHAPTER_OF_GOODS if chapter else bool(cint(item.is_stock_item or item.is_fixed_asset))
    )


def tell_about_withholding(doc, method=None):
    """`validate` of Purchase Invoice: what nobody has chosen should not go unnoticed."""
    from fbr_e_invoicing.api.fbr_taxpayer import ACTIVE, STATUS_FIELD

    if doc.docstatus or doc.get(CHOICE_FIELD) or cint(doc.get("is_return")) or not is_used(doc.company):
        return
    before = doc.get_doc_before_save()
    if before and all(before.get(field) == doc.get(field) for field in (RULE_FIELD, "supplier")):
        return
    supplier = get_supplier(doc.supplier)
    name = frappe.bold(doc.supplier_name or doc.supplier)
    if doc.get(RULE_FIELD):
        text = _("{0} is not an active taxpayer: 5% of the value of the goods is kept back for FBR.")
    elif (
        supplier.get("country") in (None, "", "Pakistan")
        and supplier.get(STATUS_FIELD) != ACTIVE
        and not is_inactive(supplier)
        and get_amounts(doc, OF_VALUE)
    ):
        text = _(
            "It is not known whether {0} is an active taxpayer, so no sales tax is kept back. Use Check "
            "Taxpayer Status on the supplier."
        )
    else:
        return
    frappe.msgprint(text.format(name), indicator="orange", alert=True)


# ============================================================
# ON THE COMPANY
# ============================================================


def set_accounts(doc, method=None):
    """`validate` of Company: the accounts that nobody has chosen."""
    if not cint(doc.get(COMPANY_FIELD)) or doc.is_new():
        return
    from fbr_e_invoicing.pakistan_tax_setup import get_or_create_account

    for fieldname, account_name in ACCOUNTS.values():
        if not doc.get(fieldname):
            doc.set(fieldname, get_or_create_account(doc.name, account_name))


# ============================================================
# IN THE REPORTS
# ============================================================


def get_withheld(names):
    """{invoice: {kind: amount}} of these Purchase Invoices, in company currency."""
    tax, invoice = frappe.qb.DocType("Purchase Taxes and Charges"), frappe.qb.DocType("Purchase Invoice")
    result = defaultdict(lambda: defaultdict(float))
    for name, company, account, amount in (
        frappe.qb.from_(tax)
        .inner_join(invoice)
        .on(invoice.name == tax.parent)
        .select(tax.parent, invoice.company, tax.account_head, tax.base_tax_amount_after_discount_amount)
        .where((tax.parenttype == "Purchase Invoice") & tax.parent.isin(names) & (tax[ROW_FIELD] == 1))
    ).run():
        fieldname, _account_name = ACCOUNTS["Sales Tax on Services"]
        is_service = account == frappe.get_cached_value("Company", company, fieldname)
        result[name]["Sales Tax on Services" if is_service else "Sales Tax"] += flt(amount)
    return result


def get_missing(names):
    """{invoice: amount} that had to be kept back from inactive suppliers, but was not.

    `names` are invoices of such suppliers. What somebody has chosen counts as right.
    """
    invoice, item = frappe.qb.DocType("Purchase Invoice"), frappe.qb.DocType("Purchase Invoice Item")
    missing = defaultdict(float)
    for name, item_code, amount in (
        frappe.qb.from_(item)
        .inner_join(invoice)
        .on(invoice.name == item.parent)
        .select(item.parent, item.item_code, item.base_net_amount)
        .where(invoice.name.isin(names) & (invoice.is_return == 0) & (invoice.is_internal_supplier == 0))
        .where(invoice[RULE_FIELD].isnull() | (invoice[RULE_FIELD] == ""))
        .where(invoice[CHOICE_FIELD].isnull() | (invoice[CHOICE_FIELD] == ""))
    ).run():
        if is_taxable_good(item_code):
            missing[name] += flt(amount) * VALUE_RATE / 100
    return {name: flt(amount, 2) for name, amount in missing.items() if flt(amount, 2) > 0}
