"""Goods that move between premises of the same taxpayer, Sales Tax General Order 25 of 2026.

That is no supply, so there is no digital invoice. A Stock Transfer Note goes with the goods instead:
without either of them, FBR takes them for goods that were sold without an invoice.
"""

from collections import defaultdict

import frappe
from frappe import _
from frappe.query_builder.functions import Sum
from frappe.utils import cint, cstr, flt, get_datetime, get_link_to_form

from fbr_e_invoicing.api.build_fbr_payload import get_address
from fbr_e_invoicing.utils import is_fbr_enabled

NOTE = "FBR Stock Transfer Note"
NOTE_ITEM = "FBR Stock Transfer Note Item"
# Annexure-A prescribes these words.
ENDORSEMENT = "STOCK TRANSFER — NOT A TAXABLE SUPPLY"

# What goes to a subcontractor leaves the premises of the taxpayer: this order is not about it.
PURPOSES = ("Material Transfer", "Material Transfer for Manufacture")
ADDRESS_FIELDS = ("address_line_1", "address_line_2", "city", "state", "pin")

NO_NOTE = "No Note"
NOT_BOOKED = "Not Booked"
IN_TRANSIT = "In Transit"
RECEIVED = "Received"
WITH_DIFFERENCE = "Received with Difference"


# ============================================================
# PREMISES
# ============================================================


def get_premises(warehouse, address_name=None):
    """The address of a warehouse: the one chosen, the one that belongs to it, or that of the group it is
    in. "" if nobody has entered one."""
    if address_name:
        return get_address("Warehouse", warehouse, address_name).text
    while warehouse:
        if address := get_address("Warehouse", warehouse).text:
            return address
        *parts, parent = frappe.get_cached_value(
            "Warehouse", warehouse, [*ADDRESS_FIELDS, "parent_warehouse"]
        ) or ("",)
        if address := ", ".join(part for part in parts if part):
            return address
        warehouse = parent
    return ""


@frappe.whitelist()
def get_warehouse_address(warehouse: str):
    frappe.get_cached_doc("Warehouse", warehouse).check_permission("read")
    return get_premises(warehouse)


def is_transit(warehouse):
    """Whether it stands for goods on the road and not for a building."""
    return frappe.get_cached_value("Warehouse", warehouse, "warehouse_type") == "Transit"


def leaves_premises(from_warehouse, to_warehouse, addresses=None):
    """Whether goods go from one address to another. Not if it is unknown where a warehouse is.

    `addresses`: {warehouse: address}, for those who ask often.
    """
    if is_transit(from_warehouse):
        # They left before.
        return False
    if is_transit(to_warehouse):
        return True
    one, other = (
        " ".join((addresses[name] if addresses else get_premises(name)).casefold().split())
        for name in (from_warehouse, to_warehouse)
    )
    return bool(one and other and one != other)


# ============================================================
# FROM A STOCK ENTRY
# ============================================================


def get_noted_quantities(rows, include_drafts=False):
    """{row of a Stock Entry: quantity on the notes}. A second lorry has a note of its own."""
    if not rows:
        return {}
    note, item = frappe.qb.DocType(NOTE), frappe.qb.DocType(NOTE_ITEM)
    found = (
        frappe.qb.from_(item)
        .join(note)
        .on(note.name == item.parent)
        .select(item.stock_entry_detail, Sum(item.qty))
        .where(item.stock_entry_detail.isin(list(rows)))
        .where(note.docstatus.isin([0, 1] if include_drafts else [1]))
        .groupby(item.stock_entry_detail)
    ).run()
    return {row: flt(qty) for row, qty in found}


def get_open_transfers(entry):
    """{(from, to): [rows]} of a Stock Entry, with the quantity that is on no note yet as `open_qty`.

    What leaves the premises comes first.
    """
    noted = get_noted_quantities([row.name for row in entry.items], include_drafts=True)
    transfers = defaultdict(list)
    for row in entry.items:
        if not (row.s_warehouse and row.t_warehouse) or is_transit(row.s_warehouse):
            continue
        open_qty = flt(flt(row.qty) - noted.get(row.name, 0), row.precision("qty"))
        if open_qty > 0:
            row.open_qty = open_qty
            transfers[row.s_warehouse, row.t_warehouse].append(row)
    return dict(sorted(transfers.items(), key=lambda pair: not leaves_premises(*pair[0])))


def _get_receiver(rows, warehouse):
    """Where goods go in the end that a Stock Entry only puts on the road: the Material Request knows."""
    if not is_transit(warehouse):
        return warehouse
    requested = {row.material_request_item for row in rows if row.get("material_request_item")}
    receivers = requested and set(
        frappe.get_all("Material Request Item", filters={"name": ["in", requested]}, pluck="warehouse")
    )
    return receivers.pop() if receivers and len(receivers) == 1 else ""


@frappe.whitelist()
def get_dispatch(stock_entry: str):
    """What the next note for a Stock Entry says: the goods between two of its warehouses."""
    entry = frappe.get_doc("Stock Entry", stock_entry)
    entry.check_permission("read")
    if entry.docstatus == 2 or entry.purpose not in PURPOSES:
        frappe.throw(_("Choose a Stock Entry that moves goods from one warehouse to another."))
    transfers = get_open_transfers(entry)
    if not transfers:
        notes = frappe.get_all(NOTE, filters={"stock_entry": entry.name, "docstatus": ["<", 2]}, pluck="name")
        frappe.throw(
            _("All goods of this Stock Entry are on a Stock Transfer Note already: {0}").format(
                ", ".join(get_link_to_form(NOTE, name) for name in notes)
            )
            if notes
            else _("This Stock Entry moves no goods from one warehouse to another."),
            title=_("Stock Transfer Note"),
        )
    (source, target), rows = next(iter(transfers.items()))
    receiver = _get_receiver(rows, target)
    chosen = {
        entry.from_warehouse: entry.get("source_warehouse_address"),
        entry.to_warehouse: entry.get("target_warehouse_address"),
    }
    return {
        "company": entry.company,
        "stock_entry": entry.name,
        "from_warehouse": source,
        "from_address": get_premises(source, chosen.get(source)),
        "to_warehouse": receiver,
        # Whoever chose an address for the road meant the one of the receiver.
        "to_address": get_premises(receiver, chosen.get(target)),
        "items": [
            {
                "item_code": row.item_code,
                "description": row.item_name or row.item_code,
                "hs_code": frappe.get_cached_value("Item", row.item_code, "custom_hs_code"),
                "qty": row.open_qty,
                "uom": row.uom,
                "amount": flt(flt(row.basic_amount) * row.open_qty / flt(row.qty), 2),
                "stock_entry_detail": row.name,
            }
            for row in rows
        ],
    }


@frappe.whitelist()
def make_stock_transfer_note(source_name: str, target_doc: str | None = None):
    """Draft of the next note for a Stock Entry."""
    frappe.has_permission(NOTE, "create", throw=True)
    note = frappe.new_doc(NOTE)
    note.update(get_dispatch(source_name))
    note.update(get_signatory())
    return note


@frappe.whitelist()
def get_signatory():
    """Who authorises a dispatch: usually whoever writes the note."""
    user = frappe.session.user
    designation = frappe.db.get_value("Employee", {"user_id": user, "status": "Active"}, "designation")
    return {
        "authorised_by": frappe.get_cached_value("User", user, "full_name"),
        "authorised_designation": designation or "",
    }


def remind_about_note(doc, method=None):
    """`on_submit` of Stock Entry"""
    if doc.purpose not in PURPOSES or not is_fbr_enabled(doc.company):
        return
    if not frappe.has_permission(NOTE, "create"):
        return
    if any(leaves_premises(*pair) for pair in get_open_transfers(doc)):
        frappe.msgprint(
            _(
                "These goods go to another address. They need a Stock Transfer Note for the road: Create > "
                "Stock Transfer Note."
            ),
            title=_("FBR"),
            indicator="orange",
            alert=True,
        )


# ============================================================
# WHAT MOVED, AND WHAT THE NOTES SAY
# ============================================================


def get_moved_goods(company, from_date, to_date, count_only=False):
    """Rows of the submitted Stock Entries that moved goods to another address, and the warehouses that
    have none: (rows, warehouses). `count_only`: the number of Stock Entries that lack a note."""
    entry, detail = frappe.qb.DocType("Stock Entry"), frappe.qb.DocType("Stock Entry Detail")
    query = (
        frappe.qb.from_(detail)
        .join(entry)
        .on(entry.name == detail.parent)
        .where((entry.docstatus == 1) & (entry.company == company) & entry.purpose.isin(PURPOSES))
        .where(entry.posting_date[from_date:to_date])
        .where(detail.s_warehouse.notnull() & detail.t_warehouse.notnull())
    )
    pairs = [
        pair
        for pair in query.select(detail.s_warehouse, detail.t_warehouse).distinct().run()
        if all(pair) and not is_transit(pair[0])
    ]
    addresses = {name: get_premises(name) for name in {name for pair in pairs for name in pair}}
    unknown = sorted(name for name, address in addresses.items() if not address and not is_transit(name))
    leaving = {pair for pair in pairs if leaves_premises(*pair, addresses)}
    if not leaving:
        return (0 if count_only else []), unknown
    rows = (
        query.where(detail.s_warehouse.isin([source for source, _target in leaving]))
        .select(
            detail.name,
            detail.parent.as_("stock_entry"),
            entry.posting_date,
            entry.posting_time,
            detail.s_warehouse.as_("from_warehouse"),
            detail.t_warehouse.as_("to_warehouse"),
            detail.item_code,
            detail.item_name,
            detail.qty,
            detail.uom,
            detail.basic_amount,
        )
        .orderby(entry.posting_date, entry.posting_time, detail.parent, detail.idx)
        .run(as_dict=True)
    )
    rows = [row for row in rows if (row.from_warehouse, row.to_warehouse) in leaving]
    noted = get_noted_quantities([row.name for row in rows])
    for row in rows:
        row.open_qty = max(flt(flt(row.qty) - noted.get(row.name, 0), 6), 0)
    if count_only:
        return len({row.stock_entry for row in rows if row.open_qty}), unknown
    return rows, unknown


def get_register(company, from_date, to_date):
    """(rows, warehouses without an address): every dispatch of the period with what the books say about
    it. Paragraph (V) of the order wants the two compared each month."""
    moved, unknown = get_moved_goods(company, from_date, to_date)
    note, item = frappe.qb.DocType(NOTE), frappe.qb.DocType(NOTE_ITEM)
    rows = (
        frappe.qb.from_(item)
        .join(note)
        .on(note.name == item.parent)
        .select(
            note.name.as_("note"),
            note.status,
            note.dispatched_on,
            note.from_warehouse,
            note.to_warehouse,
            note.vehicle_no,
            note.stock_entry,
            note.received_on,
            item.item_code,
            item.description,
            item.qty,
            item.uom,
            item.amount,
            item.received_qty,
            item.stock_entry_detail,
        )
        .where((note.company == company) & (note.docstatus == 1))
        .where(note.dispatched_on[get_datetime(from_date) : get_datetime(f"{to_date} 23:59:59")])
        .orderby(note.dispatched_on, note.name, item.idx)
    ).run(as_dict=True)
    entries = {row.stock_entry for row in rows if row.stock_entry}
    booked = entries and set(
        frappe.get_all("Stock Entry", filters={"name": ["in", entries], "docstatus": 1}, pluck="name")
    )
    for row in rows:
        row.is_booked = row.stock_entry in (booked or ())
        row.difference = flt(flt(row.received_qty) - flt(row.qty), 6) if row.received_on else 0.0
    for row in moved:
        if row.open_qty:
            rows.append(
                frappe._dict(
                    status=NO_NOTE,
                    dispatched_on=get_datetime(f"{row.posting_date} {row.posting_time}"),
                    from_warehouse=row.from_warehouse,
                    to_warehouse=row.to_warehouse,
                    stock_entry=row.stock_entry,
                    item_code=row.item_code,
                    description=row.item_name,
                    qty=row.open_qty,
                    uom=row.uom,
                    amount=flt(flt(row.basic_amount) * row.open_qty / flt(row.qty), 2),
                    is_booked=True,
                    difference=0.0,
                )
            )
    return sorted(rows, key=lambda row: get_datetime(row.dispatched_on)), unknown


def get_print_data(doc):
    """What Annexure-A of the order wants on the note."""
    from fbr_e_invoicing.api.fbr_documents import get_notice
    from fbr_e_invoicing.api.fbr_letterhead import get_letterhead

    title = _("STOCK TRANSFER NOTE")
    dispatched_on = frappe.format(doc.dispatched_on, "Datetime")
    details = [
        title,
        (_("No"), doc.name),
        (_("Dispatched"), dispatched_on),
        (_("From"), doc.from_warehouse),
        (_("To"), doc.to_warehouse),
        (_("Vehicle"), doc.vehicle_no),
    ]
    return frappe._dict(
        letterhead=get_letterhead(doc, details),
        title=title,
        notice=get_notice(doc),
        endorsement=ENDORSEMENT,
        facts=[
            (_("Stock Transfer Note No."), doc.name),
            (_("Date & Time of Dispatch"), dispatched_on),
            (_("STRN"), cstr(doc.strn)),
        ],
        transport=[
            (_("Vehicle Registration No."), cstr(doc.vehicle_no)),
            (_("Driver"), cstr(doc.driver_name)),
            (_("Driver CNIC"), cstr(doc.driver_cnic)),
        ],
        premises=[
            (_("Despatching Unit"), get_warehouse_name(doc.from_warehouse), cstr(doc.from_address)),
            (_("Receiving Warehouse"), get_warehouse_name(doc.to_warehouse), cstr(doc.to_address)),
        ],
        is_received=bool(doc.received_on),
        received_on=frappe.format(doc.received_on, "Datetime") if doc.received_on else "",
        with_values=any(flt(row.amount) for row in doc.items),
        precision=cint(frappe.db.get_default("float_precision")) or 3,
    )


def get_warehouse_name(warehouse):
    """Without the abbreviation of the Company at its end."""
    return frappe.get_cached_value("Warehouse", warehouse, "warehouse_name") or cstr(warehouse)
