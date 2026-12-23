from unittest.mock import patch

import frappe
import requests

from fbr_e_invoicing.api import fbr_queue
from fbr_e_invoicing.api.fbr_rejection import correct_rejected_invoices, get_rejected_invoices
from fbr_e_invoicing.api.fbr_test_case import FBRTestCase, fbr_answer

REJECTED, ACCEPTED = fbr_answer("Invalid"), fbr_answer()
OLD, NEW = "0101.2100", "0101.2900"


class TestRejectedInvoices(FBRTestCase):
    def setUp(self):
        super().setUp()
        if not frappe.db.exists("HS Code", NEW):
            frappe.get_doc(doctype="HS Code", code_number=NEW).insert()

    def rejected(self, **values):
        doc = self.invoice(submit=True, **values)
        self.process(doc, REJECTED)
        return doc

    def get_names(self):
        return [row.name for row in get_rejected_invoices(self.item)["invoices"]]

    def test_rows_can_be_corrected_until_fbr_has_the_invoice(self):
        doc = self.rejected()
        doc.items[0].custom_hs_code = NEW
        doc.save()
        post = self.process(doc, ACCEPTED)
        self.assertEqual(post.call_args.kwargs["json"]["items"][0]["hsCode"], NEW)
        self.assertEqual((doc.custom_fbr_status, doc.grand_total), ("Valid", 236))

        doc.items[0].custom_hs_code = OLD
        self.assertRaisesRegex(frappe.ValidationError, "already has this invoice", doc.save)
        # Anything else can still be updated.
        doc.reload()
        doc.po_no = "PO-1"
        doc.save()

    def test_rows_wait_for_a_lost_answer(self):
        doc = self.invoice(submit=True)
        self.process(doc, requests.ReadTimeout("slow"))
        doc.items[0].custom_hs_code = NEW
        self.assertRaisesRegex(frappe.ValidationError, "its answer was lost", doc.save)

    def test_the_item_corrects_all_its_rejected_invoices(self):
        first, second, accepted = self.rejected(), self.rejected(), self.invoice(submit=True)
        self.process(accepted, ACCEPTED)
        other_item = self._item(f"{self.item} 2", frappe.db.get_value("Item", self.item, "custom_sale_type"))
        self.rejected(items=[{"item_code": other_item, "qty": 1, "rate": 5}])
        # As long as the item says the same, sending them again would not help.
        self.assertEqual(self.get_names(), [])

        frappe.db.set_value("Item", self.item, "custom_hs_code", NEW)
        self.assertEqual(self.get_names(), [first.name, second.name])
        self.assertEqual(get_rejected_invoices(self.item)["invoices"][0].message, "Bad HS Code")
        self.assertEqual(
            correct_rejected_invoices(self.item), {"queued": [first.name, second.name], "skipped": []}
        )
        self.assertEqual(self.get_names(), [])
        for doc in (first, second):
            post = self.send(doc, ACCEPTED)
            self.assertEqual(post.call_args.kwargs["json"]["items"][0]["hsCode"], NEW)

    def test_only_those_who_may_submit_can_correct(self):
        self.rejected()
        frappe.db.set_value("Item", self.item, "custom_hs_code", NEW)
        with self.set_user(self.user("Stock User")):
            self.assertEqual(self.get_names(), [])
            self.assertEqual(correct_rejected_invoices(self.item), {"queued": [], "skipped": []})
        self.assertEqual(frappe.db.count("FBR Queue"), 0)

    def test_one_that_fails_does_not_stop_the_others(self):
        first, second = self.rejected(), self.rejected()
        frappe.db.set_value("Item", self.item, "custom_hs_code", NEW)
        queue_invoice = fbr_queue.queue_invoice
        reason = "Not this one"

        def refuse_first(doctype, docname, **options):
            if docname == first.name:
                frappe.throw(reason)
            return queue_invoice(doctype, docname, **options)

        with patch("fbr_e_invoicing.api.fbr_queue.queue_invoice", refuse_first):
            result = correct_rejected_invoices(self.item)
        self.assertEqual(result["queued"], [second.name])
        self.assertEqual(
            result["skipped"], [{"doctype": first.doctype, "name": first.name, "reason": reason}]
        )
        # It is as it was before.
        first.reload()
        self.assertEqual(first.items[0].custom_hs_code, OLD)
