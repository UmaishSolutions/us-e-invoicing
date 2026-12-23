"""Sales tax on the retail price of 3rd Schedule goods, section 3(2)(a) of the Sales Tax Act.

Soap, soft drinks, cement in retail packing and other goods of the 3rd Schedule are taxed on the
retail price that is printed on them, whatever the customer pays. For taxes on something else than
the net amount ERPNext has custom types in the taxes table since version 16.33. This app adds the
type "On Retail Price" and uses it wherever such goods are sold. All other goods are taxed as with
"On Net Total".

ERPNext loads this file with every sales document. So the rest of the app is only imported where it is
needed: a problem there must not stop anybody from opening an invoice.

The browser does the same in public/js/fbr_retail_price.js.
"""

import frappe
from frappe.utils import cint, cstr, flt

FIELD = "custom_fbr_retail_price"
TAXES = "Sales Taxes and Charges"
MODULE = "FBR E-Invoicing"
ON_NET_TOTAL = "On Net Total"
ON_RETAIL_PRICE = "On Retail Price"
THIRD_SCHEDULE_SCENARIO_IDS = ("SN008", "SN027")


# ============================================================
# PRICES
# ============================================================


def is_third_schedule(sale_type):
    return bool(sale_type) and (
        frappe.get_cached_value("FBR Sale Type", sale_type, "scenario_id") in THIRD_SCHEDULE_SCENARIO_IDS
    )


def get_row_price(row):
    """The retail price of one stock UOM without sales tax. 0 for goods taxed on their value."""
    item_code = row.get("custom_fbr_advance_item") or row.get("item_code")
    item = item_code and frappe.get_cached_value("Item", item_code, ["custom_sale_type", FIELD], as_dict=True)
    item = item or frappe._dict()
    if not is_third_schedule(row.get("custom_sale_type") or item.custom_sale_type):
        return 0.0
    return flt(row.get(FIELD)) or flt(item.get(FIELD))


def get_retail_value(row, price=None):
    """The retail price of everything on a row, in company currency. Negative on returns."""
    price = flt(row.get(FIELD)) if price is None else price
    quantity = flt(row.get("qty"))
    if row.get("custom_fbr_advance_item"):
        # An advance receipt invoice bills "1" of a sum. This is the quantity which that pays for.
        quantity = abs(flt(row.get("custom_fbr_advance_qty"))) * (-1 if quantity < 0 else 1)
    return price * quantity * (flt(row.get("conversion_factor")) or 1)


@frappe.whitelist()
def get_retail_price(item_code: str, sale_type: str | None = None):
    """For the browser: the retail price on a new row."""
    if not frappe.has_permission("Item", "read", doc=item_code):
        return 0
    return get_row_price({"item_code": item_code, "custom_sale_type": sale_type})


@frappe.whitelist()
def get_sales_tax_accounts(company: str):
    """For the browser: the accounts whose tax is charged on retail prices. None without FBR."""
    from fbr_e_invoicing.api.fbr_tax import SALES_TAX, classify_tax_account
    from fbr_e_invoicing.utils import is_fbr_enabled

    if not (is_fbr_enabled(company) and frappe.has_permission("Company", "read", doc=company)):
        return []
    accounts = frappe.get_all(
        "Account",
        filters={"company": company, "is_group": 0},
        or_filters={"account_type": ["in", ["Tax", "Chargeable"]], "custom_fbr_tax_type": SALES_TAX},
        order_by="name",
        pluck="name",
    )
    return [account for account in accounts if classify_tax_account(account) == SALES_TAX]


# ============================================================
# CALCULATION
# ============================================================


class TaxOnRetailPrice:
    """Extends the sales documents of ERPNext, see `extend_doctype_class` in hooks.py."""

    def calculate_taxes_and_totals(self):
        use_retail_price(self)
        super().calculate_taxes_and_totals()


def use_retail_price(doc):
    """Note the retail price on each row, and charge the sales tax on it."""
    from fbr_e_invoicing.api.fbr_tax import SALES_TAX, classify_tax_account
    from fbr_e_invoicing.utils import is_fbr_enabled

    if cint(doc.get("is_consolidated")) or not is_fbr_enabled(doc.get("company")):
        return
    rows, taxes = doc.get("items") or [], doc.get("taxes") or []
    for row in rows:
        row.set(FIELD, get_row_price(row))

    # A return gives back what was charged on its original.
    if (cint(doc.get("is_return")) and doc.get("return_against")) or not is_offered():
        return
    if not any(row.get(FIELD) for row in rows) or any(
        cint(tax.included_in_print_rate) and tax.charge_type == "On Item Quantity" for tax in taxes
    ):
        return
    for tax in taxes:
        if tax.charge_type == ON_NET_TOTAL and classify_tax_account(tax.account_head) == SALES_TAX:
            tax.charge_type = ON_RETAIL_PRICE


def get_taxable_base(calc, item, tax):
    """What ERPNext applies the rate of an "On Retail Price" tax to, in the currency of the document.

    ERPNext asks for every item, and twice if prices include the tax: to find the net amount, and
    to calculate the tax on it.
    """
    _spare_from_discounts(calc)
    if flt(item.get(FIELD)):
        return get_retail_value(item) / (flt(calc.doc.conversion_rate) or 1)
    if not cint(tax.included_in_print_rate):
        return item.net_amount

    if item.get("_unrounded_net_amount") is not None:
        return item._unrounded_net_amount
    # A discount carried over from an order or delivery note comes after the net amount was found.
    is_discounted = calc.discount_amount_applied or (
        flt(item.get("mapped_additional_discount_amount")) and flt(item.net_amount) != flt(item.amount)
    )
    if is_discounted or not flt(item.qty):
        return item.net_amount
    return flt(item.amount) / _add_taxes(calc, item, 1, inside_price=True)


def _add_taxes(calc, item, net, retail_value=0, inside_price=False):
    """`net` with the taxes on it and on `retail_value`: all of them, or those that prices include."""
    rates = calc._load_item_tax_rate(item.item_tax_rate)
    amounts, totals, total = {}, {}, net
    for tax in calc.doc.taxes:
        base = {
            ON_NET_TOTAL: net,
            ON_RETAIL_PRICE: retail_value or net,
            "On Previous Row Amount": amounts.get(cint(tax.row_id), 0),
            "On Previous Row Total": totals.get(cint(tax.row_id), 0),
        }.get(tax.charge_type, 0)
        if inside_price and not cint(tax.included_in_print_rate):
            base = 0
        amounts[tax.idx] = base * flt(calc._get_tax_rate(tax, rates)) / 100
        total += amounts[tax.idx]
        totals[tax.idx] = total
    return total


def _spare_from_discounts(calc):
    """A discount on the grand total must not count on the tax on retail prices getting less.

    ERPNext spreads it over the net amounts, as a share of the grand total without fixed taxes. As
    fixed it only knows taxes of type "Actual" and "On Item Quantity".
    """
    if "get_total_for_discount_amount" in vars(calc):
        return
    get_total = calc.get_total_for_discount_amount

    def get_total_without_fixed_taxes():
        if calc.doc.apply_discount_on == "Net Total":
            return get_total()
        rate = flt(calc.doc.conversion_rate) or 1
        return get_total() - sum(
            _add_taxes(calc, item, 0, get_retail_value(item) / rate)
            for item in calc._items
            if flt(item.get(FIELD))
        )

    calc.get_total_for_discount_amount = get_total_without_fixed_taxes


# ============================================================
# THE TYPE IN THE TAXES TABLE
# ============================================================


def is_offered():
    return ON_RETAIL_PRICE in cstr(frappe.get_meta(TAXES).get_options("charge_type")).split("\n")


def offer_charge_type():
    """Add "On Retail Price" to the types of a tax, if ERPNext can calculate it."""
    from erpnext.controllers.taxes_and_totals import calculate_taxes_and_totals

    if hasattr(calculate_taxes_and_totals, "get_item_taxable_base"):
        _set_charge_types([ON_RETAIL_PRICE])


def withdraw_charge_type():
    """Frappe removes this change together with the app, unless it was made to somebody else's list.

    The amounts on existing documents stay. But ERPNext would not let anybody change or return them
    with a type that it does not know.
    """
    if is_offered():
        _set_charge_types([])
    frappe.db.set_value(
        TAXES, {"charge_type": ON_RETAIL_PRICE}, "charge_type", ON_NET_TOTAL, update_modified=False
    )


def _set_charge_types(own_types):
    key = {"doc_type": TAXES, "field_name": "charge_type", "property": "options"}
    name = frappe.db.exists("Property Setter", key)
    setter = (
        frappe.get_doc("Property Setter", name)
        if name
        else frappe.get_doc(
            {
                "doctype": "Property Setter",
                "doctype_or_field": "DocField",
                "property_type": "Text",
                "module": MODULE,
                "is_system_generated": 1,
                **key,
            }
        )
    )
    # ERPNext may have got more types since the last time.
    types = setter.value
    if setter.module == MODULE:
        types = frappe.db.get_value("DocField", {"parent": TAXES, "fieldname": "charge_type"}, "options")
    types = [charge_type for charge_type in cstr(types).split("\n") if charge_type != ON_RETAIL_PRICE]
    value = "\n".join([*types, *own_types])
    if setter.value != value:
        setter.value = value
        setter.save(ignore_permissions=True)
