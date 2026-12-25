import frappe
from frappe.utils import add_days, add_to_date, now_datetime, nowdate

from fbr_e_invoicing.api import fbr_stock_transfer
from fbr_e_invoicing.api.fbr_dashboard import get_notices
from fbr_e_invoicing.api.fbr_stock_transfer import (
    NOTE,
    get_premises,
    leaves_premises,
    make_stock_transfer_note,
)
from fbr_e_invoicing.api.fbr_test_case import STANDARD, FBRTestCase
from fbr_e_invoicing.fbr_e_invoicing.report.fbr_stock_transfer_register.fbr_stock_transfer_register import (
    execute,
)

PARTICULARS = {
    "vehicle_no": "les 1234",
    "driver_cnic": "3520212345671",
    "authorised_by": "Bilal Example",
    "authorised_designation": "Store Manager",
}


class TestStockTransferNote(FBRTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        name = cls.company.name
        frappe.db.set_value("Company", name, "custom_fbr_strn", "3277876123456")
        frappe.clear_document_cache("Company", name)
        cls.goods = cls._item(f"{cls.item} Goods", STANDARD, is_stock_item=1)
        cls.factory = cls._warehouse("Factory", address_line_1="12 Industrial Estate", city="Lahore")
        cls.shop = cls._warehouse("Depot", address_line_1="3 Port Road", city="Karachi")
        cls.next_door = cls._warehouse("Packing", address_line_1="12  industrial estate", city="LAHORE")
        cls.nowhere = cls._warehouse("Somewhere")
        cls._entry("Material Receipt", [{"t_warehouse": cls.factory, "qty": 100, "basic_rate": 250}])

    @classmethod
    def _warehouse(cls, name, **values):
        return (
            frappe.get_doc(doctype="Warehouse", warehouse_name=name, company=cls.company.name, **values)
            .insert()
            .name
        )

    @classmethod
    def _entry(cls, purpose, items, submit=True, **values):
        doc = frappe.get_doc(
            doctype="Stock Entry",
            stock_entry_type=purpose,
            purpose=purpose,
            company=cls.company.name,
            items=[{"item_code": cls.goods, "uom": "Nos", "conversion_factor": 1, **row} for row in items],
            **values,
        ).insert()
        return doc.submit() if submit else doc

    def transfer(self, target=None, qty=10, **values):
        row = {"s_warehouse": self.factory, "t_warehouse": target or self.shop, "qty": qty}
        return self._entry("Material Transfer", [row], **values)

    def note(self, entry, submit=True, **values):
        note = make_stock_transfer_note(entry.name)
        note.update({**PARTICULARS, **values})
        note.insert()
        return note.submit() if submit else note

    def register(self, **filters):
        period = {"from_date": add_days(nowdate(), -5), "to_date": nowdate()}
        _columns, rows, message, _chart, summary = execute(
            {"company": self.company.name, **period, **filters}
        )
        return rows, message, {row["label"]: row["value"] for row in summary}

    def test_premises(self):
        self.assertEqual(get_premises(self.factory), "12 Industrial Estate, Lahore")
        self.assertEqual(get_premises(self.nowhere), "")
        self.assertTrue(leaves_premises(self.factory, self.shop))
        # The same address, however somebody has typed it.
        self.assertFalse(leaves_premises(self.factory, self.next_door))
        self.assertFalse(leaves_premises(self.factory, self.nowhere))
        # An address of its own comes before the fields, and what the group has comes last.
        self._address("Warehouse", self.shop)
        self.assertEqual(get_premises(self.shop), "1 Main Road, Lahore")
        group = self._warehouse("Southern Punjab", is_group=1, city="Multan")
        self.assertEqual(get_premises(self._warehouse("Cold Store", parent_warehouse=group)), "Multan")

    def test_note_for_a_stock_entry(self):
        entry = self.transfer()
        note = self.note(entry)
        self.assertEqual(
            (note.status, note.strn, note.vehicle_no), ("In Transit", "3277876123456", "LES 1234")
        )
        self.assertEqual(note.driver_cnic, "35202-1234567-1")
        self.assertEqual((note.from_warehouse, note.to_warehouse), (self.factory, self.shop))
        self.assertEqual(note.to_address, "3 Port Road, Karachi")
        [row] = note.items
        self.assertEqual((row.item_code, row.hs_code, row.qty, row.uom), (self.goods, "0101.2100", 10, "Nos"))
        self.assertEqual((row.amount, note.total_value), (2500, 2500))
        with self.assertRaisesRegex(frappe.ValidationError, "already"):
            make_stock_transfer_note(entry.name)

    def test_every_lorry_has_its_own_note(self):
        entry = self.transfer(qty=10)
        first = self.note(entry, submit=False)
        first.items[0].qty = 6
        first.save().submit()
        second = make_stock_transfer_note(entry.name)
        self.assertEqual((second.items[0].qty, second.items[0].amount), (4, 1000))
        second.update(PARTICULARS)
        second.items[0].qty = 5
        second.insert()
        with self.assertRaisesRegex(frappe.ValidationError, "only 4"):
            second.submit()
        first.cancel()
        self.assertEqual(first.status, "Cancelled")
        second.reload()
        second.submit()

    def test_note_for_each_pair_of_warehouses(self):
        self.transfer(target=self.next_door, qty=5)
        entry = self._entry(
            "Material Transfer",
            [
                {"s_warehouse": self.factory, "t_warehouse": self.next_door, "qty": 1},
                {"s_warehouse": self.factory, "t_warehouse": self.shop, "qty": 2},
            ],
        )
        # What goes on the road comes first.
        self.assertEqual(self.note(entry).to_warehouse, self.shop)
        self.assertEqual(make_stock_transfer_note(entry.name).to_warehouse, self.next_door)

    def test_goods_that_are_booked_as_in_transit(self):
        road = self._warehouse("On the Road", warehouse_type="Transit")
        entry = self.transfer(target=road)
        note = make_stock_transfer_note(entry.name)
        self.assertFalse(note.to_warehouse)
        note.update({**PARTICULARS, "to_warehouse": road})
        with self.assertRaisesRegex(frappe.ValidationError, "on the road"):
            note.insert()
        note.update({"to_warehouse": self.shop})
        note.insert()
        self.assertEqual(note.to_address, "3 Port Road, Karachi")
        # Their arrival needs no note.
        arrival = self._entry(
            "Material Transfer",
            [{"s_warehouse": road, "t_warehouse": self.shop, "qty": 10}],
            outgoing_stock_entry=entry.name,
        )
        self.assertEqual(fbr_stock_transfer.get_open_transfers(arrival), {})

    def test_what_fbr_wants_on_it(self):
        entry = self.transfer()
        note = self.note(entry, submit=False, vehicle_no="", authorised_designation="")
        with self.assertRaises(frappe.ValidationError):
            note.submit()
        messages = str(frappe.get_message_log()[-1])
        for text in ("Vehicle Registration No", "Designation"):
            self.assertIn(text, messages)
        self.assertNotIn("CNIC", messages)
        note.reload()
        note.driver_cnic = "123"
        self.assertRaisesRegex(frappe.ValidationError, "13 digits", note.save)

    def test_another_company_is_no_transfer(self):
        note = make_stock_transfer_note(self.transfer().name)
        other = frappe.db.get_value("Warehouse", {"company": ["!=", self.company.name], "is_group": 0})
        note.to_warehouse = other
        self.assertRaisesRegex(frappe.ValidationError, "Sales Invoice", note.insert)

    def test_receipt(self):
        note = self.note(self.transfer())
        note.received_on = add_to_date(note.dispatched_on, hours=-1)
        self.assertRaisesRegex(frappe.ValidationError, "before they were", note.save)
        note.reload()
        note.received_on = now_datetime()
        self.assertRaisesRegex(frappe.ValidationError, "who has received", note.save)
        note.reload()
        note.update({"received_on": now_datetime(), "received_by": "Sana Example"})
        note.items[0].received_qty = 10
        note.save()
        self.assertEqual(note.status, "Received")
        note.items[0].received_qty = 8
        note.save()
        self.assertEqual(note.status, "Received with Difference")

    def test_kept_for_six_years(self):
        note = self.note(self.transfer(), submit=False)
        draft = note.name
        note.delete()
        self.assertFalse(frappe.db.exists(NOTE, draft))
        note = self.note(self.transfer())
        note.cancel()
        self.assertRaisesRegex(frappe.ValidationError, "kept until", note.delete)
        note.db_set("dispatched_on", add_to_date(now_datetime(), years=-7))
        note.delete()

    def test_register(self):
        noted, open_, late, drafted = (self.transfer(qty=qty) for qty in (1, 2, 3, 4))
        self.transfer(target=self.next_door)
        self.transfer(target=self.nowhere)
        self.note(noted)
        late_note = self.note(late, dispatched_on=add_days(now_datetime(), -4))
        late_note.update({"received_on": now_datetime(), "received_by": "Sana Example"})
        late_note.items[0].received_qty = 2
        late_note.save()
        self.note(drafted, submit=False)
        by_hand = frappe.get_doc(
            doctype=NOTE,
            company=self.company.name,
            from_warehouse=self.factory,
            to_warehouse=self.shop,
            items=[
                {
                    "item_code": self.goods,
                    "description": "Goods",
                    "hs_code": "0101.2100",
                    "qty": 7,
                    "uom": "Nos",
                }
            ],
            **PARTICULARS,
        ).insert()
        by_hand.submit()

        rows, message, summary = self.register()
        found = {row.qty: (row.status, row.stock_entry, bool(row.what_to_do)) for row in rows}
        self.assertEqual(
            found,
            {
                1: ("In Transit", noted.name, False),
                2: ("No Note", open_.name, True),
                3: ("Received with Difference", late.name, True),
                # A draft does not travel with the goods.
                4: ("No Note", drafted.name, True),
                7: ("In Transit", None, True),
            },
        )
        self.assertIn(self.nowhere, message)
        self.assertEqual(summary["Stock Transfer Notes"], 3)
        self.assertEqual(summary["Transfers Without a Note"], 2)
        self.assertEqual(summary["Received with Difference"], 1)
        rows, _message, _summary = self.register(only_to_check=1)
        self.assertEqual({row.qty for row in rows}, {2, 3, 4, 7})
        rows, _message, _summary = self.register(warehouse=self.next_door)
        self.assertEqual(rows, [])

    def test_reminder_and_notice(self):
        frappe.clear_messages()
        self.transfer(target=self.next_door)
        self.assertNotIn("Stock Transfer Note", str(frappe.get_message_log()))
        entry = self.transfer()
        self.assertIn("Stock Transfer Note", str(frappe.get_message_log()))

        def get_texts():
            return [
                notice["text"] for notice in get_notices(self.company.name) if "Transfer" in notice["text"]
            ]

        self.assertEqual(len(get_texts()), 1)
        self.note(entry)
        self.assertEqual(get_texts(), [])

    def test_who_may_do_what(self):
        entry = self.transfer(submit=False)
        with self.set_user(self.user("Accounts User")):
            self.assertRaises(frappe.PermissionError, make_stock_transfer_note, entry.name)
        with self.set_user(self.user("Stock User")):
            note = self.note(entry)
            self.assertEqual(note.status, "In Transit")
            self.assertEqual(note.authorised_by, "Bilal Example")

    def test_print(self):
        self.set_company(custom_fbr_strn="3277876123456")
        note = self.note(self.transfer())
        html = frappe.get_print(NOTE, note.name, NOTE)
        for text in (
            "STOCK TRANSFER — NOT A TAXABLE SUPPLY",
            "LES 1234",
            "35202-1234567-1",
            "3277876123456",
            "0101.2100",
            "2,500.00",
            "Bilal Example",
            "12 Industrial Estate",
        ):
            self.assertIn(text, html)
        # Nothing that makes it look like a tax invoice.
        self.assertNotIn("DigitalInvoicingSystemLogo", html)
