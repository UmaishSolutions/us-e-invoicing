# Copyright (c) 2027, Umaish Solutions and contributors
# For license information, please see license.txt

import re

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import (
    add_years,
    cstr,
    flt,
    get_datetime,
    get_last_day,
    get_link_to_form,
    getdate,
    now_datetime,
    nowdate,
)

from fbr_e_invoicing.api.fbr_stock_transfer import (
    IN_TRANSIT,
    RECEIVED,
    WITH_DIFFERENCE,
    get_noted_quantities,
    get_premises,
    get_signatory,
    is_transit,
)
from fbr_e_invoicing.fbr_e_invoicing.doctype.fbr_logs.fbr_logs import RETENTION_YEARS
from fbr_e_invoicing.utils import get_company_field


class FBRStockTransferNote(Document):
    """Goes with goods between two premises of the same taxpayer. No supply, so no digital invoice."""

    def before_insert(self):
        if not self.authorised_by:
            self.update(get_signatory())

    def validate(self):
        self.check_warehouses()
        self.strn = cstr(get_company_field(self.company, "custom_fbr_strn")).strip()
        self.currency = frappe.get_cached_value("Company", self.company, "default_currency")
        self.from_address = self.from_address or get_premises(self.from_warehouse)
        self.to_address = self.to_address or get_premises(self.to_warehouse)
        self.vehicle_no = " ".join(cstr(self.vehicle_no).upper().split())
        self.set_driver_cnic()
        for row in self.items:
            if flt(row.qty) <= 0:
                frappe.throw(_("Row {0}: enter how much is dispatched.").format(row.idx))
        self.total_value = flt(sum(flt(row.amount) for row in self.items), 2)
        self.set_status()

    def check_warehouses(self):
        if self.from_warehouse == self.to_warehouse:
            frappe.throw(_("The goods have to go to another warehouse."))
        for warehouse in (self.from_warehouse, self.to_warehouse):
            company, is_group = frappe.get_cached_value("Warehouse", warehouse, ["company", "is_group"])
            if company != self.company:
                frappe.throw(
                    _(
                        "{0} belongs to {1}. Goods for another company are a supply: they need a Sales Invoice, "
                        "not a Stock Transfer Note."
                    ).format(warehouse, company)
                )
            if is_group:
                frappe.throw(_("{0} is a group. Choose the warehouse itself.").format(warehouse))
            if is_transit(warehouse):
                frappe.throw(
                    _(
                        "{0} only stands for goods on the road. Choose the warehouse where they arrive."
                    ).format(warehouse)
                )

    def set_driver_cnic(self):
        digits = re.sub(r"\D", "", cstr(self.driver_cnic))
        if digits and len(digits) != 13:
            frappe.throw(_("The CNIC of the driver has 13 digits."))
        self.driver_cnic = f"{digits[:5]}-{digits[5:12]}-{digits[12]}" if digits else ""

    def before_submit(self):
        missing = [label for label, value in self.get_particulars() if not value]
        missing += [_("Row {0}: {1}").format(row.idx, _("HS Code")) for row in self.items if not row.hs_code]
        if missing:
            frappe.throw(missing, title=_("Missing on the Stock Transfer Note"), as_list=True)
        self.check_quantities()

    def get_particulars(self):
        """[(label, value)] of Annexure-A that ERPNext does not insist on."""
        return [
            (_("STRN, on the Company"), self.strn),
            *(
                (_(self.meta.get_label(fieldname)), cstr(self.get(fieldname)).strip())
                for fieldname in (
                    "from_address",
                    "to_address",
                    "vehicle_no",
                    "driver_cnic",
                    "authorised_by",
                    "authorised_designation",
                )
            ),
        ]

    def check_quantities(self):
        """The notes of one Stock Entry cannot have more on them than it moves."""
        rows = {row.stock_entry_detail for row in self.items if row.stock_entry_detail}
        if not rows:
            return
        noted = get_noted_quantities(rows)
        moved = dict(
            frappe.get_all(
                "Stock Entry Detail",
                filters={"name": ["in", rows], "parent": self.stock_entry},
                fields=["name", "qty"],
                as_list=True,
            )
        )
        for row in self.items:
            if row.stock_entry_detail not in moved:
                # Typed by hand, or the Stock Entry was changed since. The register shows the difference.
                continue
            left = flt(flt(moved[row.stock_entry_detail]) - noted.get(row.stock_entry_detail, 0), 6)
            if flt(row.qty) - left > 0.000001:
                frappe.throw(
                    _("Row {0}: {1} has only {2} {3} left that are on no other note.").format(
                        row.idx, get_link_to_form("Stock Entry", self.stock_entry), left, row.uom
                    )
                )

    def before_update_after_submit(self):
        """The warehouse acknowledges what has arrived, paragraph (IV) of the order."""
        if self.received_on:
            if get_datetime(self.received_on) < get_datetime(self.dispatched_on):
                frappe.throw(_("The goods cannot arrive before they were dispatched."))
            if get_datetime(self.received_on) > now_datetime():
                frappe.throw(_("{0} cannot be in the future.").format(_(self.meta.get_label("received_on"))))
            if not cstr(self.received_by).strip():
                frappe.throw(_("Enter who has received the goods."))
        self.set_status()

    def set_status(self):
        if self.docstatus == 0:
            self.status = "Draft"
        elif not self.received_on:
            self.status = IN_TRANSIT
        else:
            differs = any(abs(flt(row.received_qty) - flt(row.qty)) > 0.000001 for row in self.items)
            self.status = WITH_DIFFERENCE if differs else RECEIVED

    def on_cancel(self):
        self.db_set("status", "Cancelled")

    def on_trash(self):
        """Paragraph (V): six years. The number of a cancelled note explains the gap in the series."""
        keep_until = add_years(get_last_day(self.dispatched_on), RETENTION_YEARS)
        if self.docstatus == 2 and getdate(nowdate()) <= getdate(keep_until):
            frappe.throw(
                _("This Stock Transfer Note has to be kept until {0}.").format(
                    frappe.format(keep_until, "Date")
                )
            )
