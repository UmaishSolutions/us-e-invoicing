import json
from unittest.mock import patch

import frappe
import requests
from frappe.utils import add_days, add_to_date, get_datetime, now_datetime

from fbr_e_invoicing.api import fbr_queue, fbr_submission
from fbr_e_invoicing.api.fbr_client import UNAUTHORIZED, UNCONFIRMED, describe_connection_error
from fbr_e_invoicing.api.fbr_queue import _enqueue_worker as enqueue_worker
from fbr_e_invoicing.api.fbr_status import get_state
from fbr_e_invoicing.api.fbr_submission import record_fbr_invoice_number
from fbr_e_invoicing.api.fbr_test_case import FBRTestCase, fbr_answer
from fbr_e_invoicing.patches.v1_8.update_fbr_records import mark_lost_answers, update_queue
from fbr_e_invoicing.utils import SETTINGS

OFFLINE = requests.exceptions.ConnectTimeout("no route to FBR")
SLOW = requests.ReadTimeout("slow")
BROKEN = fbr_answer(http_status=500, body={"message": "Oops"})
NUMBER = "1234567DI1747119701593"
# Errors as version 0.0.1 noted them, with what `requests` really says.
OLD_ERROR = "FBR HTTP Connection error: HTTPSConnectionPool(host='gw.fbr.gov.pk', port=443): {0}"
OLD_OFFLINE = OLD_ERROR.format("Max retries exceeded with url: /di (Caused by NewConnectionError('refused'))")
OLD_SLOW = OLD_ERROR.format("Read timed out. (read timeout=30.0)")
OLD_BROKEN = "FBR HTTP Connection error: ('Connection aborted.', RemoteDisconnected('Remote end closed'))"


class TestFBRQueue(FBRTestCase):
    def queued(self, **values):
        """A submitted invoice in the queue."""
        doc = self.invoice(submit=True, **values)
        fbr_queue.add_to_queue(doc.doctype, doc.name)
        return doc

    def minutes_to_wait(self, doc):
        item = self.queue_item(doc)
        return round((get_datetime(item.next_retry_at) - now_datetime()).total_seconds() / 60)

    def run_worker(self, *answers):
        with self.fbr_says(*answers) as post:
            fbr_queue.run_worker(self.company.name)
        return post

    def notifications(self):
        return frappe.get_all(
            "Notification Log", {"document_type": "Sales Invoice"}, pluck="subject", order_by="creation"
        )

    # ---------------------------------------------------------------- adding

    def test_automatic_posting_is_optional(self):
        self.assertFalse(self.queue_item(self.invoice(submit=True)))
        self.set_company(custom_fbr_sales_invoice_posting="Automatic")
        self.assertTrue(self.queue_item(self.invoice(submit=True)))
        self.assertFalse(self.queue_item(self.invoice(submit=True, custom_submit_to_fbr=0)))

        self.set_company(custom_fbr_sales_invoice_posting="Manual")
        doc = self.invoice(submit=True)
        doc.is_created_using_pos = 1
        fbr_submission.queue_on_submit(doc)
        self.assertTrue(self.queue_item(doc))

    def test_ticked_after_the_invoice_was_submitted(self):
        self.set_company(custom_fbr_sales_invoice_posting="Automatic")
        doc = self.invoice(submit=True, custom_submit_to_fbr=0)
        doc.custom_submit_to_fbr = 1
        doc.save()
        self.assertTrue(self.queue_item(doc))
        doc.custom_submit_to_fbr = 0
        doc.save()
        self.assertFalse(self.queue_item(doc))

    def test_a_problem_with_the_queue_does_not_stop_the_sale(self):
        self.set_company(custom_fbr_sales_invoice_posting="Automatic")
        with patch("fbr_e_invoicing.api.fbr_queue.queue_invoice", side_effect=Exception("boom")):
            doc = self.invoice(submit=True)
        self.assertEqual(doc.docstatus, 1)

    def test_a_deadlock_stops_the_sale(self):
        """By then the database has undone the sale. Nobody may be told that it was submitted."""
        self.set_company(custom_fbr_sales_invoice_posting="Automatic")
        doc = self.invoice()
        with patch("fbr_e_invoicing.api.fbr_queue.queue_invoice", side_effect=frappe.QueryDeadlockError):
            self.assertRaises(frappe.QueryDeadlockError, doc.submit)

    def test_one_entry_per_invoice(self):
        doc = self.queued()
        self.assertEqual(self.queue_item(doc).name, f"Sales Invoice: {doc.name}")
        # Somebody adds it a moment after this one has looked.
        exists = frappe.db.exists
        with patch.object(
            frappe.db, "exists", lambda dt, *args, **kw: dt != "FBR Queue" and exists(dt, *args, **kw)
        ):
            self.assertEqual(fbr_queue.queue_invoice(doc.doctype, doc.name), "queued")
        self.assertEqual(frappe.db.count("FBR Queue", {"document_name": doc.name}), 1)

    def test_entries_from_before_version_1_11(self):
        """They have a number of a series as their name."""
        doc = self.queued()
        frappe.db.set_value("FBR Queue", self.queue_item(doc).name, "name", "FBR-Q-00001")
        self.assertEqual(fbr_queue.queue_invoice(doc.doctype, doc.name), "queued")
        self.assertEqual(frappe.db.count("FBR Queue", {"document_name": doc.name}), 1)
        self.send(doc, fbr_answer())
        self.assertEqual(doc.custom_fbr_status, "Valid")
        self.assertFalse(self.queue_item(doc))

    def test_disabled_company_never_queues(self):
        doc = self.invoice(submit=True)
        self.set_company(custom_fbr_enabled=0)
        self.assertRaises(frappe.ValidationError, fbr_queue.add_to_queue, doc.doctype, doc.name)

    def test_posting_several_at_once(self):
        good, unticked = self.invoice(submit=True), self.invoice(submit=True, custom_submit_to_fbr=0)
        draft, reported = self.invoice(), self.invoice(submit=True)
        self.process(reported, fbr_answer())
        names = [good.name, unticked.name, draft.name, reported.name, "missing", good.name]
        result = fbr_queue.post_invoices_to_fbr("Sales Invoice", frappe.as_json(names))
        self.assertEqual(result["queued"], [good.name])
        self.assertEqual([row["name"] for row in result["skipped"]], names[1:5])
        self.assertTrue(all(row["reason"] for row in result["skipped"]))
        self.assertEqual(frappe.db.count("FBR Queue"), 1)
        # Twice in the queue would be twice at FBR.
        self.assertEqual(fbr_queue.add_to_queue(good.doctype, good.name), {"state": "queued"})
        self.assertEqual(frappe.db.count("FBR Queue"), 1)

    # --------------------------------------------------------------- outcomes

    def test_rejected_invoice_goes_back_to_its_user(self):
        doc = self.invoice(submit=True)
        self.process(doc, fbr_answer("Invalid"))
        self.assertFalse(self.queue_item(doc))
        self.assertEqual(self.notifications(), [f"FBR did not accept {doc.name}"])
        self.assertEqual(get_state(doc)["messages"][0]["text"], "Bad HS Code")

        # Once it is queued again, the old answer no longer counts.
        fbr_queue.add_to_queue(doc.doctype, doc.name)
        doc.reload()
        self.assertFalse(doc.custom_fbr_status or doc.custom_fbr_response)

    def test_users_are_not_flooded(self):
        for _count in range(12):
            fbr_queue.tell_submitter(
                frappe._dict(owner="Administrator", document_type="Sales Invoice", document_name="X"),
                "S",
                "M",
            )
        self.assertEqual(len(self.notifications()), 10)
        frappe.db.delete("Notification Log")
        frappe.db.set_single_value(SETTINGS, "notify_submitter", 0)
        self.process(self.invoice(submit=True), fbr_answer("Invalid"))
        self.assertEqual(self.notifications(), [])

    def test_outage_does_not_use_up_attempts(self):
        doc, other = self.queued(), self.queued()
        for _attempt in range(12):
            self.send(doc, OFFLINE)
        item = self.queue_item(doc)
        self.assertEqual((item.status, item.retry_count, item.failure_type), ("Pending", 0, "network_error"))
        self.assertFalse(doc.custom_fbr_status or self.notifications())
        self.assertIn("did not answer in time", get_state(doc)["waiting_for"])
        # Those who look after the server find the details in the log.
        log = frappe.get_last_doc("FBR Logs", {"document_name": doc.name})
        self.assertEqual(json.loads(log.response_data)["connectionError"], "no route to FBR")

        # The others wait as well, until the pause is over or somebody asks for it.
        with patch("frappe.enqueue") as enqueue:
            enqueue_worker(doc.company)
            enqueue.assert_not_called()
            fbr_queue.post_invoice_to_fbr(other.doctype, other.name)
            enqueue_worker(doc.company)
            enqueue.assert_called_once()
        self.assertEqual(self.run_worker(fbr_answer(), fbr_answer(number="7654321DI2")).call_count, 2)
        self.assertEqual(frappe.db.count("FBR Queue"), 0)

    def test_connection_problems_in_plain_words(self):
        pool = "HTTPSConnectionPool(host='gw.fbr.gov.pk', port=443): Max retries exceeded (Caused by {0})"
        for error, text in (
            (OFFLINE, "did not answer in time"),
            (SLOW, "did not answer in time"),
            (requests.exceptions.SSLError("EOF"), "no secure connection"),
            (requests.exceptions.ProxyError("403"), "proxy server"),
            (
                requests.ConnectionError(pool.format("Failed to resolve 'gw.fbr.gov.pk'")),
                "address was not found",
            ),
            (requests.ConnectionError(pool.format("[Errno 101] Network is unreachable")), "offline"),
            (requests.ConnectionError(pool.format("[Errno 111] Connection refused")), "refused"),
            (requests.ConnectionError("Connection aborted.", ConnectionResetError(104)), "broke off"),
            (requests.RequestException("something new"), "something new"),
        ):
            self.assertIn(text, describe_connection_error(error))

    def test_the_worker_stops_at_a_connection_problem(self):
        for answer in (
            OFFLINE,
            SLOW,
            fbr_answer(http_status=401, body={}),
            fbr_answer(http_status=503, body={}),
        ):
            frappe.db.delete("FBR Queue")
            fbr_queue.resume(self.company.name)
            self.queued()
            self.queued()
            self.assertEqual(self.run_worker(answer).call_count, 1)
            self.assertTrue(fbr_queue.get_pause(self.company.name))

    def test_gateway_without_a_proper_answer(self):
        """FBR may have the invoice, so it is not sent again before somebody has looked."""
        for http_status in (502, 504):
            doc = self.queued()
            self.run_worker(fbr_answer(http_status=http_status, body={}))
            self.assertEqual(self.queue_item(doc).failure_type, UNCONFIRMED, http_status)

    def test_changing_the_mode_empties_the_queue(self):
        """What was waiting for the test system must not become a sale."""
        doc = self.queued()
        self.go_live()
        self.assertIsNone(self.queue_item(doc))
        self.assertIn("taken out of the queue", json.dumps(frappe.get_message_log()))
        # Back to testing: an entry whose answer was lost still has to be looked at.
        waiting, lost = self.queued(), self.queued()
        frappe.db.set_value("FBR Queue", self.queue_item(lost).name, "status", "Failed")
        company = frappe.get_doc("Company", self.company.name)
        company.custom_fbr_mode = "Sandbox Testing"
        company.save()
        self.assertIsNone(self.queue_item(waiting))
        self.assertTrue(self.queue_item(lost))

    def test_errors_of_fbr_are_retried_ever_later(self):
        doc = self.queued()
        waits = []
        for _attempt in range(9):
            self.send(doc, BROKEN)
            waits.append(self.minutes_to_wait(doc))
        self.assertEqual(waits, [15, 30, 60, 120, 240, 240, 240, 240, 240])
        self.assertFalse(doc.custom_fbr_status or self.notifications())
        self.send(doc, BROKEN)
        item = self.queue_item(doc)
        self.assertEqual((item.status, item.retry_count, item.next_retry_at), ("Failed", 10, None))
        self.assertEqual(doc.custom_fbr_status, "Error")
        self.assertEqual(self.notifications(), [f"{doc.name} could not be reported to FBR"])

        self.assertEqual(fbr_queue.add_to_queue(doc.doctype, doc.name), {"state": "needs_attention"})
        self.assertEqual(fbr_queue.post_invoice_to_fbr(doc.doctype, doc.name), {"state": "queued"})
        self.assertEqual(self.queue_item(doc).retry_count, 0)

        # The same from the list, for several at once.
        frappe.db.set_value("FBR Queue", item.name, {"status": "Failed", "retry_count": 10})
        self.assertEqual(fbr_queue.post_invoices_to_fbr(doc.doctype, [doc.name])["queued"], [doc.name])
        item = self.queue_item(doc)
        self.assertEqual((item.status, item.retry_count), ("Pending", 0))

    def test_several_errors_in_a_row_pause_the_queue(self):
        for _invoice in range(4):
            self.queued()
        self.assertEqual(self.run_worker(BROKEN).call_count, 3)
        self.assertTrue(fbr_queue.get_pause(self.company.name))

    def test_a_return_waits_for_its_original(self):
        from erpnext.controllers.sales_and_purchase_return import make_return_doc

        self.set_company(custom_fbr_return_posting="Post as Debit Note")
        doc = self.queued()
        note = make_return_doc(doc.doctype, doc.name)
        note.custom_fbr_note_reason = "Return of goods"
        note.insert().submit()
        frappe.get_doc(
            doctype="FBR Queue",
            document_type=note.doctype,
            document_name=note.name,
            company=note.company,
            status="Pending",
            created_at=add_days(now_datetime(), -1),
            next_retry_at=now_datetime(),
        ).insert()
        logs = frappe.db.count("FBR Logs")
        self.send(note, fbr_answer())
        item = self.queue_item(note)
        self.assertEqual((item.status, item.retry_count, item.failure_type), ("Pending", 0, "waiting"))
        self.assertIn(doc.name, item.error_message)
        self.assertEqual((self.minutes_to_wait(note), frappe.db.count("FBR Logs")), (15, logs))
        self.send(doc, fbr_answer())
        self.send(note, fbr_answer(number="7654321DI2"))
        self.assertEqual(note.custom_fbr_invoice_number, "7654321DI2")

    # ----------------------------------------------------- answers that got lost

    def test_lost_answer_is_never_resent_automatically(self):
        for answer in (SLOW, fbr_answer(http_status=504, body={}), fbr_answer(body={"weird": 1})):
            doc = self.invoice(submit=True)
            self.process(doc, answer)
            self.assertEqual(doc.custom_fbr_status, "Error")
            self.assertTrue(fbr_queue.is_unconfirmed(doc.doctype, doc.name))
            self.assertTrue(get_state(doc)["unconfirmed"])
            fbr_queue.process_due_items()
            self.assertFalse(self.run_worker(fbr_answer()).called)
            result = fbr_queue.post_invoices_to_fbr(doc.doctype, [doc.name])
            self.assertEqual((result["queued"], len(result["skipped"])), ([], 1))
            self.assertTrue(fbr_queue.is_unconfirmed(doc.doctype, doc.name))
            self.assertRaisesRegex(frappe.ValidationError, "IRIS", doc.cancel)
            # Not even if somebody presses Post: they may not know that the answer was lost.
            result = fbr_queue.post_invoice_to_fbr(doc.doctype, doc.name)
            self.assertEqual(result, {"state": "needs_attention"})
            self.assertTrue(fbr_queue.is_unconfirmed(doc.doctype, doc.name))

        # Only when somebody has looked in IRIS and asks for it.
        doc.reload()
        self.process(doc, fbr_answer(), confirmed=True)
        self.assertEqual(doc.custom_fbr_status, "Valid")

    def test_encryption_that_fails_before_and_after_sending(self):
        """Only as long as nothing has left this server, FBR cannot have the invoice."""

        def fail(is_sent):
            def post(url, auth, json, **_options):
                request = auth(frappe._dict(body=frappe.as_json(json).encode()))
                if is_sent:
                    self.assertIn(b"invoiceType", request.body.read())
                raise requests.exceptions.SSLError("broken")

            return post

        for is_sent in (False, True):
            doc = self.queued()
            with patch("fbr_e_invoicing.api.fbr_client.requests.post", side_effect=fail(is_sent)):
                fbr_queue.run_worker(self.company.name)
            self.assertEqual(fbr_queue.is_unconfirmed(doc.doctype, doc.name), is_sent)
            fbr_queue.resume(self.company.name)
            frappe.db.delete("FBR Queue")

    def test_entry_that_another_worker_has_taken_over(self):
        doc = self.queued()
        name = self.queue_item(doc).name
        frappe.db.set_value("FBR Queue", name, "status", "Processing")
        get_token = fbr_queue.submit_single_invoice

        def slow(*args, **kwargs):
            # Meanwhile it counts as lost, and is waiting again.
            frappe.db.set_value("FBR Queue", name, "status", "Pending")
            frappe.db.commit()  # nosemgrep
            return get_token(*args, **kwargs)

        with (
            patch("fbr_e_invoicing.api.fbr_queue.submit_single_invoice", side_effect=slow),
            self.fbr_says(fbr_answer()) as post,
        ):
            fbr_queue.process_item(name)
        post.assert_not_called()
        self.assertEqual(frappe.db.get_value("FBR Queue", name, "status"), "Pending")

    def test_error_after_acceptance_keeps_the_number(self):
        doc = self.invoice(submit=True)
        with patch("fbr_e_invoicing.api.fbr_queue.delete_item", side_effect=Exception("boom")):
            self.process(doc, fbr_answer())
        self.assertEqual((doc.custom_fbr_status, doc.custom_fbr_invoice_number), ("Valid", "7654321DI1"))
        # The scheduler clears up the entry without sending the invoice again.
        fbr_queue.recover_dead_items()
        self.assertFalse(self.queue_item(doc))

    def test_answer_that_cannot_be_saved(self):
        doc = self.queued()
        with patch(
            "fbr_e_invoicing.api.fbr_submission.save_answer", side_effect=frappe.QueryTimeoutError
        ) as save:
            self.send(doc, fbr_answer())
        self.assertEqual(save.call_count, fbr_submission.SAVE_ATTEMPTS)
        self.assertFalse(doc.custom_fbr_invoice_number)
        self.assertEqual(self.queue_item(doc).status, "Processing")
        log = frappe.get_last_doc("FBR Logs", {"document_name": doc.name})
        self.assertEqual(log.fbr_invoice_number, "7654321DI1")
        # The scheduler brings it to the invoice, and nothing is sent again.
        with self.fbr_says(fbr_answer()) as post:
            fbr_queue.recover_dead_items()
        doc.reload()
        self.assertEqual((doc.custom_fbr_status, doc.custom_fbr_invoice_number), ("Valid", "7654321DI1"))
        self.assertTrue(doc.custom_fbr_sandbox)
        self.assertFalse(self.queue_item(doc) or post.called)

    def test_answer_that_is_not_even_logged(self):
        doc = self.queued()
        with (
            patch("fbr_e_invoicing.api.fbr_submission.save_answer", side_effect=[Exception("disk full")] * 2),
            patch("fbr_e_invoicing.api.fbr_submission.sign_invoice", side_effect=Exception("disk full")),
        ):
            self.send(doc, fbr_answer())
        # Only the portal knows the number now.
        self.assertTrue(fbr_queue.is_unconfirmed(doc.doctype, doc.name))

    def test_locked_invoice_is_tried_again(self):
        doc, save_answer, tries = self.queued(), fbr_submission.save_answer, []

        def fail_once(*args, **kwargs):
            tries.append(1)
            if len(tries) == 1:
                raise frappe.QueryDeadlockError
            return save_answer(*args, **kwargs)

        with patch("fbr_e_invoicing.api.fbr_submission.save_answer", side_effect=fail_once):
            self.send(doc, fbr_answer())
        self.assertEqual((len(tries), doc.custom_fbr_status), (2, "Valid"))
        self.assertFalse(self.queue_item(doc))

    def test_deadlock_while_logging(self):
        doc, insert_log, tries = self.queued(), fbr_submission._insert_log, []

        def fail_once(*args, **kwargs):
            tries.append(1)
            if len(tries) == 1:
                raise frappe.QueryDeadlockError
            return insert_log(*args, **kwargs)

        with patch("fbr_e_invoicing.api.fbr_submission._insert_log", side_effect=fail_once):
            self.send(doc, fbr_answer())
        self.assertEqual((len(tries), doc.custom_fbr_status), (2, "Valid"))
        self.assertEqual(frappe.db.count("FBR Logs", {"document_name": doc.name}), 1)
        # In the middle of what a user does, it has to stop there.
        with patch("fbr_e_invoicing.api.fbr_submission._insert_log", side_effect=frappe.QueryDeadlockError):
            self.assertRaises(frappe.QueryDeadlockError, fbr_submission.log_attempt, doc, "Valid", {}, {})

    def test_accepted_invoice_does_not_become_an_error(self):
        """Something after it was saved goes wrong."""
        for name in ("fbr_submission._log_answer", "fbr_queue.note_submission_result"):
            doc = self.queued()
            with patch(f"fbr_e_invoicing.api.{name}", side_effect=Exception("boom")):
                self.send(doc, fbr_answer())
            self.assertEqual((doc.custom_fbr_status, doc.custom_fbr_invoice_number), ("Valid", "7654321DI1"))
            self.assertFalse(self.queue_item(doc))

    def test_old_copy_of_an_invoice_does_not_undo_the_answer(self):
        self.go_live()
        doc = self.queued()
        old, cancelled = (frappe.get_doc(doc.doctype, doc.name) for _count in range(2))
        self.send(doc, fbr_answer(number=NUMBER))
        # As ERPNext does with every POS Invoice when a shift is closed.
        old.po_no = "PO-1"
        old.save()
        doc.reload()
        self.assertEqual(
            (doc.custom_fbr_status, doc.custom_fbr_invoice_number, doc.po_no), ("Valid", NUMBER, "PO-1")
        )
        old = frappe.get_doc(doc.doctype, doc.name)
        old.custom_fbr_invoice_number, old.custom_fbr_status = None, ""
        old.items[0].custom_sale_type = "Exempt goods"
        self.assertRaisesRegex(frappe.ValidationError, "already has this invoice", old.save)
        # Version 16 and later refuse to cancel an outdated copy anyway.
        cancelled.modified = frappe.db.get_value(doc.doctype, doc.name, "modified")
        self.assertRaisesRegex(frappe.ValidationError, "FBR", cancelled.cancel)
        self.assertEqual(frappe.db.get_value(doc.doctype, doc.name, "custom_fbr_invoice_number"), NUMBER)

    def test_pos_invoices_wait_until_the_shift_is_closed(self):
        doc = self.queued()
        self.queue_item(doc).db_set("document_type", "POS Invoice")
        closing = frappe.new_doc("POS Closing Entry")
        closing.update({"name": "_FBR Closing", "company": self.company.name, "status": "Queued"})
        closing.modified = closing.creation = now_datetime()
        closing.db_insert()
        # One that is not in this shift goes on.
        self.assertEqual(fbr_queue._claim_next(self.company.name), self.queue_item(doc).name)
        self.queue_item(doc).db_set("status", "Pending")
        row = closing.append("pos_invoices", {"pos_invoice": doc.name})
        row.parent = closing.name
        row.db_insert()
        self.assertFalse(fbr_queue._claim_next(self.company.name))
        # Others go on, and so does the queue if the job that closes the shift is lost.
        other = self.queued()
        self.assertEqual(fbr_queue._claim_next(self.company.name), self.queue_item(other).name)
        frappe.db.delete("FBR Queue", {"document_name": other.name})
        closing.db_set("modified", add_to_date(now_datetime(), minutes=-20), update_modified=False)
        self.assertEqual(
            fbr_queue._claim_next(self.company.name),
            frappe.db.get_value("FBR Queue", {"document_name": doc.name}),
        )

    def test_many_invoices_are_queued_one_by_one(self):
        docs = [self.invoice(submit=True) for _count in range(2)]
        with patch.object(frappe.db, "commit", wraps=frappe.db.commit) as commit:
            fbr_queue.post_many([(doc.doctype, doc.name) for doc in docs])
        self.assertEqual(commit.call_count, 2)

    def test_crashes_before_and_after_sending(self):
        doc = self.queued()
        with patch("fbr_e_invoicing.api.fbr_submission.build_invoice_payload", side_effect=Exception("boom")):
            self.send(doc, fbr_answer())
        self.assertEqual(self.queue_item(doc).failure_type, "internal_error")
        self.assertEqual(self.queue_item(doc).status, "Pending")
        with patch("fbr_e_invoicing.api.fbr_client._read_answer", side_effect=Exception("boom")):
            self.send(doc, fbr_answer())
        self.assertTrue(fbr_queue.is_unconfirmed(doc.doctype, doc.name))

    def test_server_stops_while_sending(self):
        not_sent, sent, accepted, busy = (self.queued() for _count in range(4))
        for doc in (not_sent, sent, accepted):
            self.queue_item(doc).db_set("status", "Processing")
        self.queue_item(sent).db_set("sent_at", now_datetime())
        self.queue_item(accepted).db_set("sent_at", now_datetime())
        accepted.db_set("custom_fbr_invoice_number", "7654321DI1")

        with patch("fbr_e_invoicing.api.fbr_queue.is_job_enqueued", return_value=True):
            fbr_queue.recover_dead_items()
        self.assertEqual(self.queue_item(sent).status, "Processing")

        with patch("fbr_e_invoicing.api.fbr_queue.is_job_enqueued", return_value=False):
            fbr_queue.recover_dead_items()
        self.assertEqual(self.queue_item(not_sent).status, "Pending")
        self.assertEqual(
            (self.queue_item(sent).status, self.queue_item(sent).failure_type), ("Failed", UNCONFIRMED)
        )
        self.assertFalse(self.queue_item(accepted))
        self.assertEqual(self.queue_item(busy).status, "Pending")

    def test_an_entry_that_cannot_be_cleared_up_does_not_hold_up_the_others(self):
        first, second = self.queued(), self.queued()
        for doc in (first, second):
            self.queue_item(doc).db_set({"status": "Processing", "sent_at": now_datetime()})
        # Replaced in _keep_to_one_transaction.
        frappe.db.commit()  # nosemgrep
        read = fbr_queue.get_invoice

        def fail_once(doctype, name):
            if name == first.name:
                raise RuntimeError("broken")
            return read(doctype, name)

        with (
            patch("fbr_e_invoicing.api.fbr_queue.is_job_enqueued", return_value=False),
            patch("fbr_e_invoicing.api.fbr_queue.get_invoice", side_effect=fail_once),
        ):
            fbr_queue.recover_dead_items()
        self.assertEqual(self.queue_item(first).status, "Processing")
        self.assertEqual(self.queue_item(second).failure_type, UNCONFIRMED)

    def test_looked_up_in_iris_and_not_there(self):
        lost, other = self.invoice(submit=True), self.queued()
        self.process(lost, SLOW)
        with self.set_user(self.user()):
            self.assertRaises(frappe.PermissionError, fbr_queue.note_not_at_fbr, lost.doctype, lost.name)
        self.assertRaisesRegex(
            frappe.ValidationError, "does not wait", fbr_queue.note_not_at_fbr, other.doctype, other.name
        )
        fbr_queue.note_not_at_fbr(lost.doctype, lost.name)
        self.assertFalse(self.queue_item(lost))
        filters = {"reference_name": lost.name, "comment_type": "Info"}
        self.assertIn("Looked up in IRIS", frappe.db.get_value("Comment", filters, "content"))
        # It can be cancelled now.
        lost.reload()
        lost.cancel()

    def test_several_that_were_looked_up_in_iris(self):
        lost = [self.invoice(submit=True) for _count in range(2)]
        for doc in lost:
            self.process(doc, SLOW)
        names = [doc.name for doc in lost]
        self.assertEqual(fbr_queue.post_invoices_to_fbr("Sales Invoice", names)["queued"], [])
        result = fbr_queue.post_invoices_to_fbr("Sales Invoice", names, confirmed=True)
        self.assertEqual(result["queued"], names)

    def test_a_token_that_fbr_refuses_is_no_fault_of_the_invoice(self):
        """FBR answers with HTTP 200 and the error code 0401: this token is not for this seller."""
        body = {"validationResponse": {"statusCode": "01", "status": "Invalid", "errorCode": "0401"}}
        doc, other = self.queued(), self.queued()
        post = self.run_worker(fbr_answer(body=body))
        self.assertEqual(post.call_count, 1)
        item = self.queue_item(doc)
        self.assertEqual((item.status, item.failure_type), ("Pending", UNAUTHORIZED))
        self.assertTrue(self.queue_item(other))
        self.assertFalse(frappe.db.get_value(doc.doctype, doc.name, "custom_fbr_status"))

    def test_upgrade_sends_only_what_fbr_cannot_have(self):
        waiting, lost = ("Pending", None), ("Failed", UNCONFIRMED)
        cases = {
            ("Pending", 0, ""): waiting,
            ("Failed", 1, OLD_OFFLINE): waiting,
            ("Pending", 2, OLD_OFFLINE): waiting,
            ("Failed", 1, "FBR API error HTTP 500 | Details: Oops"): waiting,
            ("Failed", 1, "FBR API Endpoint on Company A does not match its Mode."): waiting,
            ("Failed", 1, "FBR API error HTTP 504"): lost,
            ("Failed", 1, OLD_SLOW): lost,
            ("Pending", 2, OLD_SLOW): lost,
            ("Failed", 1, OLD_BROKEN): lost,
            ("Processing", 1, OLD_OFFLINE): lost,
            ("Failed", 1, "Recovered stuck processing item after 30 minutes"): lost,
        }
        docs = []
        for status, attempts, error in cases:
            docs.append(self.queued())
            if error:
                error = f"FBR validation failed (status=Error) | {error} | full_response={{}}"
            self.queue_item(docs[-1]).db_set(
                {"status": status, "retry_count": attempts, "error_message": error}
            )
        update_queue()
        for doc, (case, expected) in zip(docs, cases.items(), strict=True):
            with self.subTest(case=case):
                item = self.queue_item(doc)
                self.assertEqual((item.status, item.failure_type), expected)
                self.assertIn(case[2], item.error_message)
                self.assertEqual("IRIS" in item.error_message, expected == lost)
                self.assertNotIn("full_response", item.error_message)

    def test_upgrade_finds_lost_answers_without_an_entry(self):
        """Version 0.0.1 removed the entry after the fifth attempt."""
        slow, offline = self.invoice(submit=True), self.invoice(submit=True)
        for doc, error in ((slow, OLD_SLOW), (offline, OLD_OFFLINE)):
            response = {"validationResponse": {"status": "Error", "error": error}}
            doc.db_set({"custom_fbr_status": "Error", "custom_fbr_response": json.dumps(response)})
        mark_lost_answers()
        # FBR's test system does not mind.
        self.assertFalse(self.queue_item(slow))
        self.go_live()
        for _again in range(2):
            mark_lost_answers()
        self.assertTrue(get_state(slow)["unconfirmed"])
        self.assertIn("Read timed out", self.queue_item(slow).error_message)
        self.assertFalse(self.queue_item(offline))

    def test_entering_the_number_by_hand(self):
        doc, other = self.invoice(submit=True), self.invoice(submit=True)
        self.process(doc, SLOW)
        now = str(now_datetime())

        def record(number=NUMBER, generated_on=now, invoice=doc):
            record_fbr_invoice_number(invoice.doctype, invoice.name, number, generated_on)

        for values, message in (
            ({"number": "1234567DI17"}, "not an FBR Invoice Number"),
            ({"number": "7654321DI1747119701593"}, "does not belong"),
            ({"generated_on": str(add_days(now_datetime(), 1))}, "between the creation"),
            ({"generated_on": str(add_days(now_datetime(), -1))}, "between the creation"),
        ):
            self.assertRaisesRegex(frappe.ValidationError, message, record, **values)
        record(f" {NUMBER.lower()} ")
        doc.reload()
        self.assertEqual((doc.custom_fbr_status, doc.custom_fbr_invoice_number), ("Valid", NUMBER))
        self.assertFalse(self.queue_item(doc))
        log = frappe.get_last_doc("FBR Logs", {"document_name": doc.name, "status": "Success"})
        # What was sent, not what the invoice would look like today.
        self.assertIn('"scenarioId": "SN001"', log.request_payload)
        self.assertEqual(log.fbr_invoice_number, NUMBER)
        self.assertRaisesRegex(frappe.ValidationError, "already has the FBR Invoice Number", record)
        self.assertRaisesRegex(frappe.ValidationError, "already has this number", record, invoice=other)

    # ------------------------------------------------------------------ worker

    def test_order_of_the_queue(self):
        old, future, retried, new = (self.queued() for _count in range(4))
        for doc, values in (
            (old, {"created_at": add_days(now_datetime(), -2)}),
            (future, {"next_retry_at": add_days(now_datetime(), 1)}),
            (retried, {"created_at": add_days(now_datetime(), -3), "retry_count": 1}),
        ):
            self.queue_item(doc).db_set(values)
        order = []
        while name := fbr_queue._claim_next(self.company.name):
            # One at a time.
            self.assertIsNone(fbr_queue._claim_next(self.company.name))
            order.append(frappe.db.get_value("FBR Queue", name, "document_name"))
            frappe.db.delete("FBR Queue", {"name": name})
        self.assertEqual(order, [new.name, retried.name, old.name])

    def test_scheduler_starts_a_worker_for_what_is_due(self):
        with patch("fbr_e_invoicing.api.fbr_queue.start_worker") as start:
            fbr_queue.process_due_items()
            start.assert_not_called()
            self.queue_item(self.queued()).db_set("next_retry_at", add_to_date(None, minutes=5))
            start.reset_mock()
            fbr_queue.process_due_items()
            start.assert_not_called()
            self.queued()
            start.reset_mock()
            fbr_queue.process_due_items()
            start.assert_called_once_with(self.company.name)

    def test_worker_gives_way_and_continues(self):
        for _count in range(2):
            self.queued()
        with (
            patch("fbr_e_invoicing.api.fbr_queue.WORKER_SECONDS", -1),
            patch("fbr_e_invoicing.api.fbr_queue._enqueue_worker") as enqueue,
        ):
            self.assertEqual(self.run_worker(fbr_answer()).call_count, 1)
            enqueue.assert_called_once_with(self.company.name)

    # ------------------------------------------------- cancelling and unticking

    def test_cancelled_and_unticked_invoices_leave_the_queue(self):
        doc = self.queued()
        self.queue_item(doc).db_set("status", "Processing")
        self.assertRaisesRegex(frappe.ValidationError, "right now", doc.cancel)
        doc.reload()
        self.queue_item(doc).db_set("status", "Pending")
        doc.cancel()
        self.assertFalse(self.queue_item(doc))

        doc = self.queued()
        doc.custom_submit_to_fbr = 0
        doc.save()
        self.assertFalse(self.queue_item(doc))
        self.assertRaisesRegex(
            frappe.ValidationError, "not ticked", fbr_queue.add_to_queue, doc.doctype, doc.name
        )

    def test_entries_can_be_removed_unless_they_are_being_sent(self):
        doc = self.queued()
        item = self.queue_item(doc)
        item.db_set("status", "Processing")
        self.assertRaises(frappe.ValidationError, item.delete)
        item.db_set("status", "Pending")
        item.delete()
        self.assertFalse(self.queue_item(doc))
        # Nor if FBR may have the invoice: nobody would be warned before it is sent a second time.
        lost = self.invoice(submit=True)
        self.process(lost, SLOW)
        self.assertRaisesRegex(frappe.ValidationError, "Not in IRIS", self.queue_item(lost).delete)

    def test_only_those_who_may_submit_can_post(self):
        doc = self.queued()
        user = self.user()
        with self.set_user(user):
            self.assertFalse(frappe.has_permission("FBR Queue", "read"))
            self.assertRaises(frappe.PermissionError, fbr_queue.post_invoice_to_fbr, doc.doctype, doc.name)
