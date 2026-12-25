"""The input tax of a month, line by line: what rows 1 to 4 of the sales tax return are made of.

The FBR Stock Statement says what has become of the same goods. FBR compares the two, so both take the
lines from here.
"""

import frappe
from frappe.query_builder.functions import Count, Sum
from frappe.utils import cint, create_batch, flt

from fbr_e_invoicing.api.build_fbr_payload import get_in_sales_tax_mode
from fbr_e_invoicing.api.fbr_annex import get_supplier_type
from fbr_e_invoicing.api.fbr_customs import IMPORT, get_declarations_of, get_declared_items
from fbr_e_invoicing.api.fbr_purchase import BATCH_SIZE, get_purchased_items
from fbr_e_invoicing.api.fbr_taxpayer import NOT_REGISTERED

# The rows of the return
REGISTERED, UNREGISTERED, IMPORTED, FIXED_ASSETS = "1", "2", "3", "4"
# Why tax is not claimed
ON_SERVICES, FROM_UNREGISTERED = "on_services", "from_unregistered"


def split_declared(purchases):
    """(the invoices whose tax was paid to the supplier, those whose tax was paid at the customs)"""
    declared = get_declarations_of("Purchase Invoice", [row.name for row in purchases if row.imported])
    return (
        [row for row in purchases if row.name not in declared],
        [row for row in purchases if row.name in declared],
    )


def get_purchase_lines(purchases, claims_service_tax):
    """The lines of invoices from `get_purchases`: `row` of the return, `value` and the `tax` that is
    claimed. `not_claimed` has what is not: {reason: amount}. A line without a row is not in the return."""
    for batch in create_batch(purchases, BATCH_SIZE):
        items = get_purchased_items([invoice.name for invoice in batch])
        for invoice in batch:
            for item in items[invoice.name]:
                yield _get_purchase_line(invoice, item, claims_service_tax)


def _get_purchase_line(invoice, item, claims_service_tax):
    sale_type = item.item_code and frappe.get_cached_value("Item", item.item_code, "custom_sale_type")
    in_mode = get_in_sales_tax_mode(sale_type, item.fed)
    tax, not_claimed, is_left_out = item.sales_tax + in_mode, {}, False
    if claims_service_tax:
        tax += item.service_tax
    elif item.service_tax:
        not_claimed[ON_SERVICES] = item.service_tax
        is_left_out = not tax
    if tax and invoice.taxpayer_status == NOT_REGISTERED and not invoice.imported:
        not_claimed[FROM_UNREGISTERED] = tax
        tax = 0.0
    if cint(item.is_fixed_asset):
        row = FIXED_ASSETS
    elif invoice.imported:
        row = IMPORTED
    else:
        row = REGISTERED if get_supplier_type(invoice, tax) == "Registered" else UNREGISTERED
    return frappe._dict(
        row="" if is_left_out else row,
        invoice=invoice,
        item_code=item.item_code,
        description=item.item_name or item.item_code,
        is_fixed_asset=cint(item.is_fixed_asset),
        is_imported=invoice.imported,
        qty=flt(item.qty),
        uom=item.uom,
        conversion_factor=flt(item.conversion_factor) or 1.0,
        value=flt(item.base_net_amount),
        rate=flt(item.rate),
        tax=tax,
        value_addition_tax=0.0,
        excise_duty=flt(item.fed - in_mode, 2),
        not_claimed=not_claimed,
    )


def get_import_lines(company, from_date, to_date):
    """The same from the Goods Declarations. The value has the duties in it, section 2(46) of the Sales Tax
    Act, and `tax` is without the value addition tax."""
    lines = []
    for item in get_declared_items(company, from_date, to_date, IMPORT, ignore_permissions=True):
        lines.append(
            frappe._dict(
                row=FIXED_ASSETS if cint(item.is_fixed_asset) else IMPORTED,
                declaration=item.declaration,
                item_code=item.item_code,
                description=item.description,
                hs_code=item.hs_code,
                is_fixed_asset=cint(item.is_fixed_asset),
                is_imported=True,
                qty=flt(item.qty),
                uom=item.uom,
                conversion_factor=None,
                value=flt(item.taxable_value),
                rate=flt(item.sales_tax_rate),
                tax=flt(item.sales_tax),
                value_addition_tax=flt(item.additional_sales_tax),
                excise_duty=flt(item.fed),
            )
        )
    return lines


def sum_up(doctype, company, from_date, to_date, *fields, **conditions):
    """[number, sum of each of these fields] of the submitted documents of a period"""
    table = frappe.qb.DocType(doctype)
    query = (
        frappe.qb.from_(table)
        .select(Count(table.name), *(Sum(table[fieldname]) for fieldname in fields))
        .where((table.company == company) & (table.docstatus == 1))
        .where(table.posting_date[from_date:to_date])
    )
    for fieldname, value in conditions.items():
        query = query.where(table[fieldname] == value)
    return list(query.run()[0])


def write_down(parts):
    """These numbers as a text to compare with a later one"""
    return " ".join(f"{flt(part):.2f}" for part in parts)
