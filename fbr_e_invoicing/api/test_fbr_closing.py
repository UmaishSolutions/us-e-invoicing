import json
from io import BytesIO
from unittest.mock import patch

import frappe
import requests
from cryptography.fernet import Fernet
from erpnext.setup.doctype.transaction_deletion_record.transaction_deletion_record import (
    get_doctypes_to_be_ignored,
)
from frappe.utils import (
    add_days,
    add_to_date,
    format_date,
    get_datetime,
    getdate,
    now_datetime,
    nowdate,
    time_diff_in_hours,
)
from pypdf import PdfWriter

from fbr_e_invoicing.api import fbr_closing, fbr_incident
from fbr_e_invoicing.api.fbr_encryption import PREFIX, decrypt_text, encrypt_text
from fbr_e_invoicing.api.fbr_print import get_fbr_print_data
from fbr_e_invoicing.api.fbr_test_case import LiveTestCase, fbr_answer
from fbr_e_invoicing.fbr_e_invoicing.doctype.fbr_logs.fbr_logs import protect_from_bulk_deletion
from fbr_e_invoicing.install import before_uninstall
from fbr_e_invoicing.patches.v1_7.encrypt_fbr_logs import execute as encrypt_old_logs

OFFLINE = requests.exceptions.ConnectTimeout("no route to FBR")


class ClosingTestCase(LiveTestCase):
    def raw(self, log, fieldname="request_payload"):
        return frappe.db.get_value("FBR Logs", log, fieldname)

    def accepted(self, number, **values):
        doc = self.invoice(submit=True, **values)
        self.process(doc, fbr_answer(number=number))
        return doc, frappe.get_last_doc("FBR Logs", {"document_name": doc.name})

    def incidents(self, **filters):
        return [
            frappe.get_doc("FBR Incident", name)
            for name in frappe.get_all(
                "FBR Incident",
                filters={"company": self.company.name, **filters},
                order_by="creation",
                pluck="name",
            )
        ]


class TestEncryptedLogs(ClosingTestCase):
    def test_encrypted_in_the_database_and_readable_elsewhere(self):
        doc, log = self.accepted("7654321DI1")
        for fieldname in ("request_payload", "response_data"):
            self.assertTrue(self.raw(log.name, fieldname).startswith(PREFIX))
            self.assertNotIn(self.customer, self.raw(log.name, fieldname))
        self.assertEqual(json.loads(log.request_payload)["buyerBusinessName"], self.customer)
        self.assertEqual(json.loads(log.response_data)["invoiceNumber"], "7654321DI1")

        # The print shows what was sent, not what the customer is called now.
        frappe.db.set_value("Customer", self.customer, "customer_name", "Renamed")
        self.assertEqual(get_fbr_print_data(doc).invoice["buyerBusinessName"], self.customer)

    def test_changed_records_and_wrong_keys_show(self):
        doc, log = self.accepted("7654321DI1")
        stored = self.raw(log.name)
        frappe.db.set_value("FBR Logs", log.name, "request_payload", stored[:-6] + "AAAA==")
        unreadable = frappe.get_doc("FBR Logs", log.name)
        self.assertTrue(unreadable.request_payload.startswith(PREFIX))
        # An invoice can still be printed.
        self.assertTrue(get_fbr_print_data(doc).invoice["items"])

        frappe.db.set_value("FBR Logs", log.name, "request_payload", stored)
        with patch(
            "frappe.utils.password.get_encryption_key",
            return_value=Fernet.generate_key().decode(),
        ):
            self.assertRaisesRegex(frappe.ValidationError, "cannot be decrypted", decrypt_text, stored)
        self.assertEqual(json.loads(decrypt_text(stored))["items"][0]["quantity"], 2)

    def test_old_records_are_encrypted_once(self):
        _doc, log = self.accepted("7654321DI1")
        plain = {"request_payload": '{"items": [], "name": "Žubair & Söns ٪"}', "response_data": ""}
        frappe.db.set_value("FBR Logs", log.name, plain, update_modified=False)
        modified = frappe.db.get_value("FBR Logs", log.name, "modified")
        encrypt_old_logs()
        first = self.raw(log.name)
        self.assertTrue(first.startswith(PREFIX))
        self.assertEqual(decrypt_text(first), plain["request_payload"])
        self.assertFalse(self.raw(log.name, "response_data"))
        self.assertEqual(frappe.db.get_value("FBR Logs", log.name, "modified"), modified)
        encrypt_old_logs()
        self.assertEqual(self.raw(log.name), first)

    def test_a_record_is_never_lost(self):
        doc = self.invoice(submit=True)
        with patch(
            "fbr_e_invoicing.fbr_e_invoicing.doctype.fbr_logs.fbr_logs.encrypt_text",
            side_effect=ValueError("no key"),
        ):
            self.process(doc, fbr_answer())
        log = frappe.get_last_doc("FBR Logs", {"document_name": doc.name})
        self.assertEqual((log.status, doc.custom_fbr_status), ("Success", "Valid"))
        self.assertEqual(json.loads(self.raw(log.name))["buyerBusinessName"], self.customer)

    def test_deleted_records_leave_no_readable_copy(self):
        doc = self.invoice(submit=True)
        self.process(doc, fbr_answer("Invalid"))
        log = frappe.get_last_doc("FBR Logs", {"document_name": doc.name})
        frappe.delete_doc("FBR Logs", log.name)
        copy = frappe.db.get_value("Deleted Document", {"deleted_name": log.name}, "data")
        self.assertIn(PREFIX, copy)
        self.assertNotIn(self.customer, copy)


class TestRetention(ClosingTestCase):
    def test_records_are_kept_for_six_years(self):
        _doc, log = self.accepted("7654321DI1")
        self.assertRaisesRegex(frappe.ValidationError, "cannot be changed", log.save)
        self.assertRaisesRegex(frappe.ValidationError, "kept until", frappe.delete_doc, "FBR Logs", log.name)
        log.db_set("submitted_at", add_to_date(now_datetime(), years=-7))
        frappe.delete_doc("FBR Logs", log.name)

    def test_records_of_tests_can_be_deleted(self):
        self.set_company(custom_fbr_mode="Sandbox Testing")
        _doc, log = self.accepted("7654321DI1")
        self.assertEqual((log.status, log.sandbox), ("Success", 1))
        frappe.delete_doc("FBR Logs", log.name)

    def test_all_transactions_of_a_company_cannot_be_deleted_at_once(self):
        _doc, log = self.accepted("7654321DI1")
        doc = frappe.get_doc(doctype="Transaction Deletion Record", company=self.company.name).insert()
        if hasattr(doc, "generate_to_delete_list"):
            doc.generate_to_delete_list()
        self.assertRaisesRegex(frappe.ValidationError, "accepted 1 invoices.*FBR Logs", doc.submit)
        doc.reload()
        # Before going live there is nothing to keep.
        log.db_set("sandbox", 1)
        protect_from_bulk_deletion(doc)

    def test_outlets_are_not_transactions(self):
        self.assertIn("FBR Outlet", get_doctypes_to_be_ignored())


class TestUninstall(ClosingTestCase):
    def test_says_what_is_lost_and_leaves_nothing_behind(self):
        jobs = {"method": ["like", "fbr_e_invoicing.%"]}
        self.accepted("7654321DI1")
        self.assertTrue(frappe.db.exists("Scheduled Job Type", jobs))
        with patch("fbr_e_invoicing.install.click.secho") as say:
            before_uninstall()
        self.assertIn("kept for six years", say.call_args.args[0])
        self.assertFalse(frappe.db.exists("Scheduled Job Type", jobs))
        self.assertFalse(frappe.db.exists("Custom HTML Block", "FBR Setup Instructions Block"))
        for doctype in ("Dock", "Desktop Icon", "Workspace Sidebar"):
            if frappe.db.table_exists(doctype):
                self.assertFalse(frappe.db.exists(doctype, {"app": "fbr_e_invoicing"}), doctype)


def blank_pdf(html):
    """A real PDF, because Frappe reads each one that is uploaded."""
    writer, output = PdfWriter(), BytesIO()
    writer.add_blank_page(210, 297)
    writer.write(output)
    return output.getvalue()


class TestIncidents(ClosingTestCase):
    def setUp(self):
        super().setUp()
        # What turns pages into PDFs differs between versions, and is not on every test server.
        patcher = patch("fbr_e_invoicing.api.fbr_incident.get_pdf", side_effect=blank_pdf)
        self.get_pdf = patcher.start()
        self.addCleanup(patcher.stop)

    def follow_up(self, minutes=0):
        """What the scheduler does, some minutes after an outage began."""
        for doc in self.incidents():
            started_on = add_to_date(get_datetime(doc.started_on), minutes=-minutes)
            doc.db_set(
                {
                    "started_on": started_on,
                    "report_by": fbr_incident.get_report_deadline(started_on),
                }
            )
        fbr_incident.check_incidents()
        return self.incidents()

    def test_short_outage_is_only_logged(self):
        doc = self.invoice(submit=True)
        self.process(doc, OFFLINE)
        self.send(doc, OFFLINE)
        (incident,) = self.incidents()
        self.assertEqual((incident.incident_type, incident.status), ("Operational Failure", "Open"))
        self.assertIn("did not answer in time", incident.reason)
        self.assertEqual(time_diff_in_hours(incident.report_by, incident.started_on), 24)
        (incident,) = self.follow_up(minutes=10)
        self.assertFalse(incident.alerted_on)

        self.send(doc, fbr_answer())
        (incident,) = self.follow_up()
        self.assertTrue(incident.restored_on)
        self.assertEqual(incident.status, "No Report Needed")
        self.assertIn("10 minutes", incident.no_report_reason)
        self.sendmail.assert_not_called()

        # The next outage is a new incident.
        self.process(self.invoice(submit=True), OFFLINE)
        self.assertEqual(len(self.incidents()), 2)

    def test_what_counts_as_an_outage(self):
        for answer, expected in (
            (fbr_answer("Invalid"), 0),
            (fbr_answer(http_status=401, body={"message": "Unauthorized"}), 1),
        ):
            self.process(self.invoice(submit=True), answer)
            self.assertEqual(len(self.incidents()), expected)

    def test_the_sandbox_reports_nothing(self):
        self.set_company(custom_fbr_mode="Sandbox Testing", custom_fbr_sandbox_token="sandbox-token")
        self.process(self.invoice(submit=True), OFFLINE)
        self.assertEqual(self.incidents(), [])

    def test_staff_are_alerted_and_reminded_once(self):
        self.process(self.invoice(submit=True), OFFLINE)
        for _run in range(2):
            (incident,) = self.follow_up(minutes=40)
        self.assertEqual(incident.status, "Open")
        self.sendmail.assert_called_once()
        self.assertEqual(self.sendmail.call_args.kwargs["recipients"], ["staff@example.com"])
        for _run in range(2):
            self.follow_up(minutes=60 * 18)
        self.assertEqual(self.sendmail.call_count, 2)
        self.assertIn("Report due", self.sendmail.call_args.kwargs["subject"])

    def test_alerts_do_not_depend_on_email(self):
        self.process(self.invoice(submit=True), OFFLINE)
        self.sendmail.side_effect = frappe.OutgoingEmailError("no account")
        (incident,) = self.follow_up(minutes=40)
        self.assertTrue(incident.alerted_on)

    def test_automatic_report_and_its_follow_up(self):
        self.set_company(
            custom_fbr_failure_reports="Automatic",
            custom_fbr_board_email="board@example.com",
            custom_fbr_commissioner_email="cir@example.com",
        )
        doc = self.invoice(submit=True)
        self.process(doc, OFFLINE)
        (incident,) = self.follow_up(minutes=40)
        self.assertEqual((incident.status, incident.reported_through), ("Reported", "Email"))
        report = self.sendmail.call_args_list[0].kwargs
        self.assertEqual(report["recipients"], ["board@example.com", "cir@example.com"])
        self.assertIn(doc.name, report["message"])
        self.assertIn("did not answer in time", report["message"])
        # The PDF is made from this too, and the network may be what is down.
        self.assertNotRegex(report["message"], r"(src|href)\s*=|url\(")
        pdf = frappe.get_doc("File", report["attachments"][0]["fid"])
        self.assertTrue(pdf.is_private)
        self.assertTrue(pdf.get_content(encodings=[]).startswith(b"%PDF"))
        # With the logo and QR code that the email itself goes without.
        self.assertIn("<img", self.get_pdf.call_args.args[0])
        self.assertNotIn("<img", report["message"])
        self.assertEqual(self.sendmail.call_count, 2)

        reported_on = incident.reported_on
        self.send(doc, fbr_answer())
        incident = self.incidents()[0]
        incident.db_set("restored_on", add_to_date(now_datetime(), seconds=1))
        for _run in range(2):
            fbr_incident.check_incidents()
            self.incidents()[0].db_set("last_sent_on", add_to_date(now_datetime(), seconds=2))
        self.assertEqual(self.sendmail.call_count, 3)
        self.assertIn("working again", self.sendmail.call_args.kwargs["subject"])
        # Yesterday's PDF is not evidence for today's.
        self.assertEqual(len(self.sendmail.call_args.kwargs["attachments"]), 1)
        self.assertEqual(self.incidents()[0].reported_on, reported_on)

    def test_a_report_that_did_not_go_out_is_open_again(self):
        self.set_company(custom_fbr_failure_reports="Automatic", custom_fbr_board_email="board@example.com")
        self.process(self.invoice(submit=True), OFFLINE)
        (incident,) = self.follow_up(minutes=40)
        self.assertEqual(incident.status, "Reported")
        frappe.get_doc(
            doctype="Email Queue",
            status="Error",
            reference_doctype=incident.doctype,
            reference_name=incident.name,
            message="x",
        ).insert(ignore_permissions=True)
        fbr_incident.check_incidents()
        (incident,) = self.incidents()
        self.assertEqual((incident.status, incident.reported_on), ("Open", None))
        self.assertIn("could not be emailed", self.sendmail.call_args.kwargs["subject"])

    def test_report_is_sent_again_once_the_connection_is_back(self):
        self.set_company(custom_fbr_failure_reports="Automatic", custom_fbr_board_email="board@example.com")
        doc = self.invoice(submit=True)
        self.process(doc, OFFLINE)
        self.sendmail.side_effect = frappe.OutgoingEmailError("no network")
        (incident,) = self.follow_up(minutes=40)
        self.assertIsNone(incident.last_sent_on)
        self.sendmail.side_effect = None
        self.send(doc, fbr_answer())
        self.incidents()[0].db_set("restored_on", add_to_date(now_datetime(), seconds=1))
        fbr_incident.check_incidents()
        self.assertTrue(self.incidents()[0].last_sent_on)

    def test_end_of_an_outage_shows_without_new_sales(self):
        self.process(self.invoice(submit=True), OFFLINE)
        frappe.db.set_value("FBR Logs", {}, "submitted_at", add_to_date(now_datetime(), minutes=-20))
        reachable = "fbr_e_invoicing.api.fbr_incident.fbr_client.ask_whether_reachable"
        with patch(reachable, return_value={"ok": False}) as ask:
            (incident,) = self.follow_up(minutes=20)
            ask.assert_called_once()
        self.assertFalse(incident.restored_on)
        with patch(reachable, return_value={"ok": True}):
            fbr_incident.check_incidents()
        (incident,) = self.incidents()
        self.assertTrue(incident.restored_on)
        self.assertEqual(incident.status, "No Report Needed")

    def test_automatic_report_without_an_address_is_tried_once(self):
        self.set_company(custom_fbr_failure_reports="Automatic")
        self.process(self.invoice(submit=True), OFFLINE)
        with patch(
            "fbr_e_invoicing.api.fbr_incident.send_report", side_effect=frappe.ValidationError
        ) as send:
            (incident,) = self.follow_up(minutes=40)
            fbr_incident.check_incidents()
        send.assert_called_once()
        self.assertTrue(incident.report_tried_on)
        self.assertEqual(incident.status, "Open")
        # The staff are told all the same.
        self.assertTrue(incident.alerted_on)

    def test_automatic_reports_need_an_address(self):
        company = frappe.get_doc("Company", self.company.name)
        company.custom_fbr_failure_reports = "Automatic"
        self.assertRaisesRegex(frappe.ValidationError, "email address", company.save)

    def test_more_of_the_same_problem(self):
        reference = self.invoice(submit=True)
        args = (self.company.name, fbr_incident.TAMPERING)
        name = fbr_incident.record_incident(*args, "First", reference=reference)
        frappe.db.set_value("FBR Incident", name, "alerted_on", now_datetime())
        # Nothing new.
        self.assertEqual(fbr_incident.record_incident(*args, "First", reference=reference), name)
        self.assertTrue(frappe.db.get_value("FBR Incident", name, "alerted_on"))
        self.assertEqual(fbr_incident.record_incident(*args, "First\nSecond", reference=reference), name)
        doc = frappe.get_doc("FBR Incident", name)
        self.assertEqual((doc.description, doc.alerted_on), ("First\nSecond", None))
        doc.db_set("status", "Reported")
        other = fbr_incident.record_incident(*args, "First\nThird", reference=reference)
        self.assertNotEqual(other, name)
        self.assertEqual(frappe.db.get_value("FBR Incident", other, "description"), "Third")

    def test_nothing_but_outages_is_reported_without_a_person(self):
        self.set_company(custom_fbr_failure_reports="Automatic", custom_fbr_board_email="board@example.com")
        fbr_incident.record_incident(self.company.name, fbr_incident.TAMPERING, "Seal broken")
        (incident,) = self.follow_up()
        self.assertEqual(incident.status, "Open")
        self.assertEqual(self.sendmail.call_args.kwargs["recipients"], ["staff@example.com"])

    def test_reporting_by_hand(self):
        doc = frappe.get_doc(
            doctype="FBR Incident",
            company=self.company.name,
            incident_type="Damage",
            started_on=add_to_date(now_datetime(), hours=-2),
            description="Till <2> fell",
        ).insert()
        self.assertRaisesRegex(frappe.ValidationError, "email addresses", doc.send_report)
        self.set_company(custom_fbr_commissioner_email="cir@example.com")
        self.assertRaisesRegex(frappe.ValidationError, "Reason", doc.send_report)
        doc.reason = "Shelf broke"
        doc.save()
        photo = frappe.get_doc(
            doctype="File",
            file_name="photo.txt",
            content="broken till",
            is_private=1,
            attached_to_doctype=doc.doctype,
            attached_to_name=doc.name,
        ).insert()
        doc.send_report()
        call = self.sendmail.call_args.kwargs
        self.assertIn({"fid": photo.name}, call["attachments"])
        self.assertIn("Till &lt;2&gt; fell", call["message"])
        self.assertEqual(doc.status, "Reported")
        self.assertRaises(frappe.ValidationError, doc.set_no_report_needed, "x")
        self.assertRaisesRegex(frappe.ValidationError, "cannot be deleted", doc.delete)

        other = frappe.get_doc(
            doctype="FBR Incident",
            company=self.company.name,
            incident_type="Equipment Not Working",
            started_on=add_to_date(now_datetime(), hours=-2),
            description="Printer",
        ).insert()
        self.assertRaisesRegex(
            frappe.ValidationError,
            "between Started On and now",
            other.mark_as_reported,
            "Letter",
            str(add_to_date(now_datetime(), hours=1)),
        )
        other.mark_as_reported("PRAL Support Portal", str(now_datetime()), report_reference="CAS-1")
        self.assertEqual((other.status, other.report_reference), ("Reported", "CAS-1"))


class TestClosings(ClosingTestCase):
    def setUp(self):
        super().setUp()
        self.day = getdate(add_days(nowdate(), -1))
        while self.day in (
            fbr_closing.get_period("Week", self.day)[1],
            fbr_closing.get_period("Month", self.day)[1],
        ):
            self.day = getdate(add_days(self.day, -1))

    def on(self, date, number=None, **values):
        """An invoice of an earlier day, accepted that day if it has a number."""
        if number:
            doc, log = self.accepted(number, **values)
            log.db_set("submitted_at", get_datetime(f"{date} 11:00:00"))
        else:
            doc = self.invoice(submit=True, **values)
        doc.db_set("posting_date", date)
        return doc

    def close(self, period="Day", date=None):
        return fbr_closing.make_closing(self.company.name, period, date or self.day)

    def test_day(self):
        self.on(self.day, "7654321DI1", taxes=(("GST 18%", 18), ("Further Tax 4%", 4)))
        self.on(self.day, "7654321DI2")
        closing = self.close()
        self.assertEqual((closing.docstatus, closing.result, closing.to_check), (1, "Balanced", ""))
        self.assertEqual((closing.invoice_count, closing.value, closing.tax), (2, 400, 36 + 36 + 8))
        self.assertEqual((closing.accepted_count, closing.accepted_value, closing.accepted_tax), (2, 400, 80))
        self.assertEqual(closing.record_count, 2)
        (row,) = closing.details
        self.assertEqual(
            (row.kind, row.fbr_status, row.sales_tax, row.further_tax, row.total),
            ("Invoice", "Valid", 72, 8, 480),
        )
        self.assertEqual(self.incidents(), [])

        self.assertRaisesRegex(frappe.ValidationError, "already closed", self.close)
        self.assertRaisesRegex(frappe.ValidationError, "not over", self.close, "Day", nowdate())
        self.assertRaisesRegex(frappe.ValidationError, "final", closing.cancel)

    def test_print(self):
        self.on(self.day, "7654321DI1", taxes=(("GST 18%", 18), ("Further Tax 4%", 4)))
        waiting = self.on(self.day)
        closing = self.close()
        page = frappe.get_print(closing.doctype, closing.name)
        for text in ("Daily Closing", "Needs Attention", "400.00", "236.00", "244.00", "Further Tax"):
            self.assertIn(text, page)
        self.assertIn(f"No FBR Invoice Number yet (1): {waiting.name}", page)
        self.assertIn(closing.seal, page)
        # Nobody was charged these.
        self.assertNotIn("Extra Tax", page)

        week = self.close("Week", add_days(self.day, -7))
        page = frappe.get_print(week.doctype, week.name)
        self.assertIn("Weekly Closing", page)
        self.assertIn(format_date(week.to_date), page)

    def test_open_ends_are_listed(self):
        waiting = self.on(self.day)
        draft = self.invoice()
        draft.db_set("posting_date", self.day)
        rejected = self.invoice(submit=True)
        self.process(rejected, fbr_answer("Invalid"))
        rejected.db_set("posting_date", self.day)
        export = self.on(self.day, custom_submit_to_fbr=0)
        closing = self.close()
        self.assertEqual(closing.result, "Needs Attention")
        lines = {line.split(" (")[0]: line.split(": ", 1)[1] for line in closing.to_check.split("\n")}
        self.assertEqual(
            lines,
            {
                "No FBR Invoice Number yet": waiting.name,
                "Rejected by FBR": rejected.name,
                "Drafts": draft.name,
            },
        )
        self.assertNotIn(export.name, closing.to_check)
        self.assertEqual((closing.accepted_count, closing.invoice_count), (0, 3))
        self.assertEqual(self.incidents(), [])

    def test_books_that_differ_from_fbr(self):
        doc = self.on(self.day, "7654321DI1")
        frappe.db.set_value("Sales Invoice Item", doc.items[0].name, "base_net_amount", 150)
        gone = self.on(self.day, "7654321DI2")
        gone.db_set("docstatus", 2)
        closing = self.close()
        self.assertIn(f"{doc.name}: FBR accepted a value of 200.00", closing.to_check)
        self.assertIn(f"{gone.name}: cancelled in ERPNext", closing.to_check)
        (incident,) = self.incidents()
        self.assertEqual(
            (incident.incident_type, incident.reference_name), ("Inconsistent Data", closing.name)
        )

    def test_changed_and_removed_records_break_the_seal(self):
        first = self.on(self.day, "7654321DI1")
        self.on(self.day, "7654321DI2")
        closing = self.close()
        self.assertEqual(closing.verify_records(), [])

        log = frappe.get_last_doc("FBR Logs", {"document_name": first.name})
        stored = self.raw(log.name)
        # Somebody with the key: it decrypts, but it is not what was sealed.
        forged = encrypt_text(decrypt_text(stored).replace('"quantity": 2.0', '"quantity": 1.0'))
        self.assertNotEqual(decrypt_text(forged), decrypt_text(stored))
        log.db_set("request_payload", forged)
        self.assertIn("do not match its seal", closing.verify_records()[0])
        (incident,) = self.incidents()
        self.assertEqual(incident.incident_type, "Tampering")
        # Somebody without it.
        log.db_set("request_payload", stored[:-6] + "AAAA==")
        self.assertIn("cannot be decrypted", closing.verify_records()[0])
        # The same text under a new key is still the same record.
        log.db_set("request_payload", encrypt_text(decrypt_text(stored)))
        self.assertEqual(closing.verify_records(), [])
        frappe.db.delete("FBR Logs", {"name": log.name})
        self.assertIn("2 sealed, 1 found", closing.verify_records()[0])
        self.assertEqual(len(self.incidents()), 1)

    def test_a_changed_seal_breaks_the_next_one(self):
        before = self.close(date=add_days(self.day, -1))
        closing = self.close()
        self.assertEqual(closing.previous_closing, before.name)
        frappe.db.set_value("FBR Closing", before.name, "seal", "0" * 64)
        self.assertTrue(closing.verify_records())

    def test_week_and_month(self):
        for period in ("Week", "Month"):
            start, end = fbr_closing.get_period(period, add_days(nowdate(), -35))
            self.on(start, "7654321DI1")
            late = add_days(start, 1)
            days = [getdate(add_days(start, n)) for n in range((end - start).days + 1)]
            for date in days[:-1]:
                self.close(date=date)
            self.on(late)
            closing = self.close(period, late)
            self.assertEqual(
                (closing.from_date, closing.to_date, closing.invoice_count, closing.value),
                (start, end, 2, 400),
            )
            self.assertIn("Days without a closing (1)", closing.to_check)
            self.assertIn("Sales changed after the daily closing (1)", closing.to_check)
            self.assertEqual(closing.record_count, 1)
            frappe.db.delete("FBR Closing", {"company": self.company.name})
            frappe.db.set_value("Sales Invoice", {"company": self.company.name}, "posting_date", nowdate())
            frappe.db.set_value("FBR Logs", {"fbr_invoice_number": "7654321DI1"}, "submitted_at", nowdate())

    def test_draft_does_not_stop_the_others(self):
        draft = frappe.get_doc(
            doctype="FBR Closing", company=self.company.name, period_type="Day", from_date=self.day
        ).insert()
        closing = self.close()
        self.assertEqual((closing.name, closing.docstatus), (draft.name, 1))

    def test_days_before_the_first_closing_are_not_missing(self):
        _start, end = fbr_closing.get_period("Week", add_days(nowdate(), -8))
        self.close(date=end)
        closing = self.close("Week", end)
        self.assertEqual((closing.result, closing.to_check), ("Balanced", ""))

    def test_scheduler(self):
        company = self.company.name
        yesterday = getdate(add_days(nowdate(), -1))
        self.assertEqual(fbr_closing.get_due_closings(company)[0], ("Day", yesterday))
        # The server was off for ten days.
        self.close(date=add_days(nowdate(), -11))
        due = fbr_closing.get_due_closings(company)
        self.assertEqual(next(date for period, date in due if period == "Day"), add_days(yesterday, -9))
        fbr_closing.close_periods()
        self.assertEqual(fbr_closing.get_due_closings(company), [])
        self.assertEqual(frappe.db.count("FBR Closing", {"company": company, "period_type": "Day"}), 11)
        self.assertTrue(frappe.db.count("FBR Closing", {"company": company, "period_type": "Week"}))

        self.set_company(custom_fbr_mode="Sandbox Testing")
        frappe.db.delete("FBR Closing", {"company": company})
        fbr_closing.close_periods()
        self.assertFalse(frappe.db.exists("FBR Closing", {"company": company}))
