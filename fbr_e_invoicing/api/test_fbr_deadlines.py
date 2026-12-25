from unittest.mock import patch

import frappe
from frappe.desk.calendar import update_event
from frappe.utils import add_days, get_last_day, getdate

from fbr_e_invoicing.api import fbr_dashboard
from fbr_e_invoicing.api.fbr_deadlines import (
    DEADLINE,
    SALES_DATA,
    create_all_deadlines,
    get_deadlines,
    get_events,
    get_panel,
    get_undeposited,
    remind,
)
from fbr_e_invoicing.api.fbr_test_case import FBRTestCase

ALL = {
    "custom_fbr_deadline_sales_tax": 1,
    "custom_fbr_deadline_provincial": 1,
    "custom_fbr_deadline_withholding": 1,
    "custom_fbr_deadline_income_tax": 1,
}


class TestDeadlines(FBRTestCase):
    def setUp(self):
        super().setUp()
        frappe.db.delete(DEADLINE)
        self.today("2026-12-24")
        patcher = patch("fbr_e_invoicing.api.fbr_deadlines.tell_staff")
        self.tell_staff = patcher.start()
        self.addCleanup(patcher.stop)

    def today(self, date):
        """Only for the deadlines: the rest of the site stays in the present."""
        if patcher := getattr(self, "clock", None):
            patcher.stop()
        else:
            self.addCleanup(lambda: self.clock.stop())
        original = getdate
        self.clock = patch(
            "fbr_e_invoicing.api.fbr_deadlines.getdate",
            lambda value=None: original(value or date),
        )
        self.clock.start()

    def track(self, **values):
        company = frappe.get_doc("Company", self.company.name)
        company.update({"custom_fbr_track_deadlines": 1, **values})
        company.save()
        return company

    def due(self, **values):
        """{(obligation, end of the period): due date} for a year."""
        company = frappe._dict(ALL, **values)
        return {
            (row.obligation, str(row.to_date)): str(row.due_date)
            for row in get_deadlines(company, "2026-07-01", "2027-06-30")
        }

    def get_rows(self, **filters):
        fields = ["obligation", "due_date", "status"]
        filters = {"company": self.company.name, **filters}
        return frappe.get_all(DEADLINE, filters=filters, fields=fields, order_by="due_date, obligation")

    def test_dates_of_the_law(self):
        due = self.due()
        self.assertEqual(due[SALES_DATA, "2026-11-30"], "2026-12-10")
        self.assertEqual(due["Sales Tax Payment", "2026-11-30"], "2026-12-15")
        self.assertEqual(due["Sales Tax Return", "2026-11-30"], "2026-12-18")
        self.assertEqual(due["Provincial Sales Tax Payment", "2027-01-31"], "2027-02-15")
        self.assertEqual(due["Provincial Sales Tax Return", "2027-02-28"], "2027-03-18")
        self.assertEqual(
            {end: date for (obligation, end), date in due.items() if obligation == "Withholding Statement"},
            {
                "2026-06-30": "2026-07-20",
                "2026-09-30": "2026-10-20",
                "2026-12-31": "2027-01-20",
                "2027-03-31": "2027-04-20",
            },
        )
        self.assertEqual(sum(obligation == "Sales Tax Return" for obligation, _end in due), 12)

    def test_income_tax_depends_on_the_taxpayer(self):
        def income_tax(**values):
            rows = self.due(**values).items()
            advance = [date for (obligation, _end), date in rows if obligation == "Advance Income Tax"]
            returns = [(end, date) for (obligation, end), date in rows if obligation == "Income Tax Return"]
            return advance, returns

        later = ["2026-09-25", "2026-12-25", "2027-03-25", "2027-06-15"]
        self.assertEqual(income_tax(), (later, [("2026-06-30", "2026-12-31")]))
        self.assertEqual(income_tax(custom_fbr_taxpayer_kind="AOP"), (later, [("2026-06-30", "2026-09-30")]))
        self.assertEqual(
            income_tax(custom_fbr_taxpayer_kind="Individual"),
            (
                ["2026-09-15", "2026-12-15", "2027-03-15", "2027-06-15"],
                [("2026-06-30", "2026-09-30")],
            ),
        )
        # A special tax year.
        for month, year_end, date in (
            ("September", "2025-09-30", "2026-09-30"),
            ("December", "2025-12-31", "2026-09-30"),
            ("March", "2026-03-31", "2026-12-31"),
        ):
            with self.subTest(month):
                self.assertEqual(income_tax(custom_fbr_tax_year_end=month)[1], [(year_end, date)])

    def test_list_follows_the_settings_of_the_company(self):
        self.track()
        rows = self.get_rows()
        # Nothing that was due before today, and no more than three months ahead.
        self.assertEqual(
            [(row.obligation, str(row.due_date)) for row in rows],
            [
                ("Advance Income Tax", "2026-12-25"),
                ("Income Tax Return", "2026-12-31"),
                (SALES_DATA, "2027-01-10"),
                ("Sales Tax Payment", "2027-01-15"),
                ("Sales Tax Return", "2027-01-18"),
                ("Withholding Statement", "2027-01-20"),
                (SALES_DATA, "2027-02-10"),
                ("Sales Tax Payment", "2027-02-15"),
                ("Sales Tax Return", "2027-02-18"),
                (SALES_DATA, "2027-03-10"),
                ("Sales Tax Payment", "2027-03-15"),
                ("Sales Tax Return", "2027-03-18"),
                ("Advance Income Tax", "2027-03-25"),
            ],
        )
        create_all_deadlines()
        self.assertEqual(self.get_rows(), rows)

        # FBR extended this one, and that one is done.
        moved = frappe.get_doc(DEADLINE, {"obligation": "Income Tax Return"})
        moved.update({"due_date": "2027-01-15"}).save()
        self.assertEqual(str(moved.first_due_date), "2026-12-31")
        done = frappe.get_doc(DEADLINE, {"obligation": "Advance Income Tax", "due_date": "2026-12-25"})
        done.update({"status": "Done", "done_on": frappe.utils.nowdate()}).save()

        self.track(custom_fbr_taxpayer_kind="Individual", custom_fbr_deadline_sales_tax=0)
        self.assertEqual(
            [(row.obligation, str(row.due_date), row.status) for row in self.get_rows()],
            [
                ("Advance Income Tax", "2026-12-25", "Done"),
                ("Income Tax Return", "2027-01-15", "Open"),
                ("Withholding Statement", "2027-01-20", "Open"),
                ("Advance Income Tax", "2027-03-15", "Open"),
            ],
        )
        self.track(custom_fbr_track_deadlines=0)
        self.assertEqual(
            [row.obligation for row in self.get_rows()], ["Advance Income Tax", "Income Tax Return"]
        )
        create_all_deadlines()
        self.assertEqual(len(self.get_rows()), 2)

    def test_titles(self):
        self.track(custom_fbr_deadline_provincial=1)
        titles = frappe.get_all(DEADLINE, {"company": self.company.name}, pluck="title")
        for title in (
            "Sales Data (Annexes C and I), December 2026",
            "Sales Tax Return, December 2026",
            "Provincial Sales Tax Payment, December 2026",
            "Withholding Statement, October to December 2026",
            "Income Tax Return, Tax Year 2026",
        ):
            self.assertIn(title, titles)

    def test_deadlines_that_people_add(self):
        values = {"doctype": DEADLINE, "company": self.company.name, "due_date": "2027-01-10"}
        other = frappe.get_doc({**values, "obligation": "Other", "title": "Professional Tax"}).insert()
        self.assertEqual((other.title, other.status, other.done_on), ("Professional Tax", "Open", None))
        with self.assertRaises(frappe.MandatoryError):
            frappe.get_doc({**values, "obligation": "Other"}).insert()

        self.track()
        with self.assertRaises(frappe.DuplicateEntryError):
            frappe.get_doc(
                {
                    **values,
                    "obligation": "Sales Tax Return",
                    "from_date": "2026-12-01",
                    "to_date": "2026-12-31",
                }
            ).insert()
        other.update({"status": "Done", "reference_no": "IT-1", "amount": 500}).save()
        self.assertEqual(getdate(other.done_on), getdate())
        other.done_on = add_days(getdate(), 1)
        self.assertRaises(frappe.ValidationError, other.save)
        other.reload()
        other.update({"status": "Open"}).save()
        self.assertEqual((other.done_on, other.reference_no, other.amount), (None, None, 0))

    def test_reminders(self):
        self.track(custom_fbr_deadline_income_tax=0, custom_fbr_deadline_withholding=0)

        def remind_on(date):
            self.tell_staff.reset_mock()
            self.today(date)
            remind()
            if not self.tell_staff.called:
                return None
            _company, subject, lines, *_rest = self.tell_staff.call_args[0]
            return subject, lines

        name = self.company.name
        payment, tax_return = "Sales Tax Payment, December 2026", "Sales Tax Return, December 2026"
        data = f"{SALES_DATA}, December 2026"
        soon, late = f"Tax deadlines of {name}", f"Tax deadlines of {name} have passed"
        payment_date, return_date = (frappe.format(date, "Date") for date in ("2027-01-15", "2027-01-18"))
        data_date = frappe.format("2027-01-10", "Date")
        self.assertIsNone(remind_on("2027-01-06"))
        self.assertEqual(remind_on("2027-01-07"), (soon, [f"{data}: due on {data_date}"]))
        self.assertEqual(remind_on("2027-01-11"), (late, [f"{data}: was due on {data_date}"]))
        frappe.get_doc(DEADLINE, {"title": data}).update({"status": "Done"}).save()
        self.assertIsNone(remind_on("2027-01-11"))
        self.assertEqual(remind_on("2027-01-12"), (soon, [f"{payment}: due on {payment_date}"]))
        self.assertIsNone(remind_on("2027-01-13"))
        self.assertEqual(
            remind_on("2027-01-15"),
            (soon, [f"{payment}: due today", f"{tax_return}: due on {return_date}"]),
        )
        self.assertEqual(remind_on("2027-01-16")[0], late)
        self.assertIsNone(remind_on("2027-01-17"))
        for title in (payment, tax_return):
            frappe.get_doc(DEADLINE, {"title": title}).update({"status": "Done"}).save()
        self.assertIsNone(remind_on("2027-01-18"))
        self.track(custom_fbr_track_deadlines=0)
        self.assertIsNone(remind_on("2027-02-15"))

    def test_withheld_tax_that_was_not_deposited(self):
        def entry(name, date, amount):
            return frappe._dict(name=name, withholding_date=getdate(date), withholding_amount=amount)

        entries = [
            entry("a", "2026-12-07", 100),
            entry("b", "2026-12-13", 50),
            entry("c", "2026-12-15", 70),
            entry("d", "2026-12-22", 30),
        ]
        deposits = {"c": 70, "a": 100}
        with (
            patch("fbr_e_invoicing.api.fbr_deadlines.get_entries", return_value=entries),
            patch(
                "fbr_e_invoicing.api.fbr_deadlines.Deposits.get_open",
                lambda self, entry: entry.withholding_amount - deposits.get(entry.name, 0),
            ),
        ):
            weeks = [(str(row.from_date), str(row.due_date), row.amount) for row in get_undeposited("X")]
            self.assertEqual(weeks, [("2026-12-07", "2026-12-20", 50), ("2026-12-21", "2027-01-03", 30)])

            # What is older than a few weeks is one sum.
            entries[:0] = [entry("d1", "2026-07-06", 10), entry("d2", "2026-09-01", 5)]
            weeks = [(str(row.from_date), str(row.to_date), row.amount) for row in get_undeposited("X")]
            self.assertEqual(weeks[0], ("2026-07-06", "2026-09-06", 15))
            self.assertEqual(len(weeks), 3)
            del entries[:2]

            self.track()
            rows = get_panel(self.company.name)["rows"]
            self.assertEqual([row.days for row in rows], [-4, 1, 7, 10, 17, 22])
            self.assertIn("50", rows[0].title)
            self.assertEqual(rows[0].route[1], "FBR Withholding Statement")
            self.track(custom_fbr_deadline_withholding=0)
            self.assertFalse([row for row in get_panel(self.company.name)["rows"] if row.route])

    def test_dashboard(self):
        self.assertEqual(
            fbr_dashboard.get_dashboard(self.company.name)["deadlines"], {"tracked": False, "rows": []}
        )
        self.track()
        with self.set_user(self.user("Accounts User")):
            deadlines = fbr_dashboard.get_dashboard(self.company.name)["deadlines"]
            self.assertTrue(deadlines["tracked"])
            self.assertEqual(deadlines["rows"][0].title, "Advance Income Tax, October to December 2026")
            self.assertEqual(deadlines["rows"][0].days, 1)
        self.track(custom_fbr_track_deadlines=0)
        with self.set_user(self.user("Accounts User")):
            # Only who may change the Company can turn it on.
            self.assertIsNone(get_panel(self.company.name))

    def test_calendar(self):
        self.track()
        field_map = {"start": "due_date", "end": "due_date", "title": "title", "allDay": 1}
        filters = [[DEADLINE, "company", "=", self.company.name]]
        events = get_events(
            DEADLINE, "2026-12-27", "2027-02-07", frappe.as_json(field_map), frappe.as_json(filters)
        )
        self.assertEqual(
            [(row.title, str(row.due_date), row.status) for row in events],
            [
                ("Income Tax Return, Tax Year 2026", "2026-12-31", "Open"),
                (f"{SALES_DATA}, December 2026", "2027-01-10", "Open"),
                ("Sales Tax Payment, December 2026", "2027-01-15", "Open"),
                ("Sales Tax Return, December 2026", "2027-01-18", "Open"),
                ("Withholding Statement, October to December 2026", "2027-01-20", "Open"),
            ],
        )
        # Moved to another day in the calendar.
        date = "2027-01-22 00:00:00"
        event = {"doctype": DEADLINE, "name": events[-1].name, "due_date": date}
        update_event(frappe.as_json(event), frappe.as_json(field_map))
        self.assertEqual(str(frappe.db.get_value(DEADLINE, events[-1].name, "due_date")), "2027-01-22")
        with self.set_user(self.user("Sales User")), self.assertRaises(frappe.PermissionError):
            get_events(DEADLINE, "2026-12-27", "2027-02-07")

    def test_end_of_months(self):
        for month in range(1, 13):
            end = get_last_day(f"2027-{month:02d}-01")
            due = self.due_of(end)
            days = [due[name].day for name in (SALES_DATA, "Sales Tax Payment", "Sales Tax Return")]
            self.assertEqual(days, [10, 15, 18])

    def due_of(self, end):
        rows = get_deadlines(frappe._dict(ALL), add_days(end, 1), add_days(end, 28))
        return {row.obligation: row.due_date for row in rows}
