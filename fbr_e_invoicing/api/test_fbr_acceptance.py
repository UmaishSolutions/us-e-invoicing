from unittest.mock import patch

import frappe

from fbr_e_invoicing.api import fbr_acceptance
from fbr_e_invoicing.api.fbr_dashboard import get_notices
from fbr_e_invoicing.api.fbr_print_formats import PRINT_FORMATS
from fbr_e_invoicing.api.fbr_test_case import FBRTestCase, LiveTestCase, fbr_answer

EMAIL = "buyer@example.com"


class TestAcceptance(LiveTestCase):
    def setUp(self):
        super().setUp()
        self.set_company(custom_fbr_email_invoices=1, custom_fbr_email_template=None)
        frappe.db.set_value("Customer", self.customer, "email_id", EMAIL)

    def accepted(self, **values):
        doc = self.invoice(submit=True, **values)
        self.process(doc, fbr_answer())
        return doc

    def run_steps(self, doc):
        """The background job. The PDF itself is made by Frappe."""
        with patch("frappe.attach_print", return_value={"fname": "1.pdf", "fcontent": b"%PDF"}) as pdf:
            fbr_acceptance.run(doc.doctype, doc.name)
        return pdf

    def test_only_accepted_invoices_are_followed_up(self):
        with patch("frappe.enqueue") as enqueue:
            doc = self.accepted()
            jobs = [call for call in enqueue.call_args_list if call.args[0].endswith("fbr_acceptance.run")]
            self.assertEqual(jobs[0].kwargs["invoice"], doc.name)
            self.assertTrue(jobs[0].kwargs["enqueue_after_commit"])
            enqueue.reset_mock()
            self.process(self.invoice(submit=True), fbr_answer("Invalid"))
            jobs = [call for call in enqueue.call_args_list if call.args[0].endswith("fbr_acceptance.run")]
            self.assertEqual(jobs, [])

    def test_invoice_by_email(self):
        doc = self.accepted()
        pdf = self.run_steps(doc)
        self.assertEqual(pdf.call_args.kwargs["print_format"], PRINT_FORMATS["Sales Invoice"])
        email = self.sendmail.call_args.kwargs
        self.assertEqual(email["recipients"], [EMAIL])
        self.assertIn(doc.name, email["subject"])
        self.assertIn("7654321DI1", email["message"])
        self.assertEqual(email["attachments"][0]["fname"], "1.pdf")
        # It is in the history of the invoice.
        communication = frappe.get_doc("Communication", email["communication"])
        self.assertEqual((communication.reference_name, communication.recipients), (doc.name, EMAIL))

    def test_text_of_the_company(self):
        template = frappe.get_doc(
            doctype="Email Template",
            name="_FBR Template",
            subject="Invoice {{ name }}",
            use_html=0,
            response="Number {{ custom_fbr_invoice_number }}",
        ).insert()
        self.set_company(custom_fbr_email_template=template.name)
        doc = self.accepted()
        self.run_steps(doc)
        email = self.sendmail.call_args.kwargs
        self.assertEqual(email["subject"], f"Invoice {doc.name}")
        self.assertIn("Number 7654321DI1", email["message"])

    def test_who_gets_no_email(self):
        doc = self.accepted()
        for company, customer in (
            ({"custom_fbr_email_invoices": 0}, EMAIL),
            ({"custom_fbr_email_invoices": 1}, ""),
        ):
            self.set_company(**company)
            frappe.db.set_value("Customer", self.customer, "email_id", customer)
            self.run_steps(doc)
        frappe.db.set_value("Customer", self.customer, "email_id", EMAIL)
        with patch.object(fbr_acceptance, "is_till_sale", return_value=True):
            self.run_steps(doc)
        self.assertFalse(self.sendmail.called)

    def test_event_for_other_apps(self):
        doc = self.accepted()
        seen = []
        with patch.object(
            type(doc), fbr_acceptance.EVENT, lambda self, *args: seen.append(self.name), create=True
        ):
            self.run_steps(doc)
        self.assertEqual(seen, [doc.name])

    def test_notification_without_code(self):
        frappe.get_doc(
            doctype="Notification",
            name="_FBR Accepted",
            subject="Accepted",
            document_type="Sales Invoice",
            event="Method",
            method=fbr_acceptance.EVENT,
            channel="System Notification",
            message="Number {{ doc.custom_fbr_invoice_number }}",
            recipients=[{"receiver_by_role": "Accounts Manager"}],
            enabled=1,
        ).insert()
        self.addCleanup(frappe.client_cache.delete_keys, "notifications::")
        doc = self.accepted()
        with patch("frappe.email.doctype.notification.notification.Notification.send") as send:
            self.run_steps(doc)
        self.assertEqual(send.call_args.args[0].name, doc.name)

    def test_broken_step_does_not_stop_the_others(self):
        def fail(doc):
            raise frappe.ValidationError("broken app")

        doc = self.accepted()
        fail.__name__ = "_tell_other_apps"
        with patch.object(fbr_acceptance, "_tell_other_apps", fail):
            self.run_steps(doc)
        self.assertTrue(self.sendmail.called)
        self.assertTrue(frappe.get_all("Error Log", filters={"method": ["like", f"%apps {doc.name}"]}))
        with patch("frappe.enqueue", side_effect=Exception("no Redis")):
            fbr_acceptance.follow_up(doc.doctype, doc.name)

    def test_missing_mail_server_is_noticed(self):
        frappe.db.set_value("Email Account", {"enable_outgoing": 1}, "enable_outgoing", 0)
        texts = " ".join(str(notice) for notice in get_notices(self.company.name))
        self.assertIn("Email Account", texts)
        self.set_company(custom_fbr_email_invoices=0)
        texts = " ".join(str(notice) for notice in get_notices(self.company.name))
        self.assertNotIn("invoices by email", texts.casefold())


class TestSandbox(FBRTestCase):
    def test_nobody_hears_of_a_test(self):
        self.set_company(custom_fbr_email_invoices=1)
        doc = self.invoice(submit=True)
        with patch.object(fbr_acceptance, "follow_up") as follow_up:
            self.process(doc, fbr_answer())
        self.assertFalse(follow_up.called)
        with patch.object(fbr_acceptance, "email_invoice") as email:
            fbr_acceptance.run(doc.doctype, doc.name)
        self.assertFalse(email.called)
