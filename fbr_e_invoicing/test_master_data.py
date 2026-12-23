from unittest.mock import Mock, patch

import frappe
import requests
from frappe.utils import random_string

from fbr_e_invoicing import master_data
from fbr_e_invoicing.api.fbr_reference import PROVINCES
from fbr_e_invoicing.api.fbr_test_case import FBRTestCase
from fbr_e_invoicing.utils import SETTINGS


class TestMasterData(FBRTestCase):
    def answers(self, hs_codes, units):
        def get(url, **kwargs):
            answer = hs_codes if url == master_data.HS_CODE_URL else units
            if isinstance(answer, Exception):
                raise answer
            if isinstance(answer, int):
                response = Mock(status_code=answer)
                response.raise_for_status.side_effect = requests.HTTPError(response=response)
                return response
            return Mock(status_code=200, json=lambda: answer)

        return patch("fbr_e_invoicing.master_data.requests.get", side_effect=get)

    def settings(self):
        doc = frappe.get_doc(SETTINGS)
        return doc.master_data_status, doc.master_data_message

    def test_fixed_lists_are_complete_and_stay(self):
        frappe.db.set_value("FBR Sale Type", "Services", "scenario_id", "SN999")
        for _run in range(2):
            master_data.create_fixed_lists()
        self.assertEqual(set(frappe.get_all("Province", pluck="name")) & set(PROVINCES), set(PROVINCES))
        self.assertEqual(
            dict(frappe.get_all("FBR Sale Type", fields=["name", "scenario_id"], as_list=True)).items()
            & master_data.SALE_TYPES.items(),
            master_data.SALE_TYPES.items(),
        )

    def test_lists_from_fbr(self):
        code = f"9999.{random_string(4)}"
        own, known, off = (f"_FBR {name} {random_string(4)}" for name in ("own", "known", "off"))
        for name, values in ((own, {"custom_fbr_uom": "MT"}), (known, {}), (off, {"enabled": 0})):
            frappe.get_doc(doctype="UOM", uom_name=name, **values).insert()
        new = f"_FBR new {random_string(4)}"
        codes = [{"hS_CODE": code, "description": "Old"}, {"hS_CODE": "", "description": "?"}, "rubbish"]
        units = [{"uoM_ID": 1, "description": name} for name in (own, known.upper(), off, new, "")]
        with self.answers(codes, units):
            master_data.sync()
        self.assertEqual(self.settings()[0], "Up to Date")
        self.assertIn("HS Codes: 1 at FBR, 1 added, 0 changed.", self.settings()[1])
        self.assertIn("Units: 4 at FBR, 1 added, 1 enabled.", self.settings()[1])
        self.assertEqual(frappe.db.get_value("HS Code", code, "description"), "Old")
        self.assertEqual(
            [
                frappe.db.get_value("UOM", name, ["custom_fbr_uom", "enabled"])
                for name in (own, known, off, new)
            ],
            [("MT", 1), (known.upper(), 1), (off, 1), (new, 1)],
        )

        # The next week. A unit that somebody has switched off by then stays off.
        codes[0]["description"] = "New"
        frappe.db.set_value("UOM", known, "enabled", 0)
        with self.answers(codes, units):
            master_data.sync()
        self.assertIn("0 added, 1 changed.", self.settings()[1])
        self.assertIn("Units: 4 at FBR, 0 added, 0 enabled.", self.settings()[1])
        self.assertEqual(frappe.db.get_value("HS Code", code, "description"), "New")
        self.assertFalse(frappe.db.get_value("UOM", known, "enabled"))

    def test_one_list_can_fail(self):
        units = [{"description": f"_FBR {random_string(4)}"}]
        for answer, message in (
            (401, "refused the token"),
            (500, "error 500"),
            (requests.ConnectTimeout("offline"), "could not be reached: it did not answer in time"),
            (requests.exceptions.JSONDecodeError("no JSON", "<html>", 0), "could not be read"),
            ({"not": "a list"}, "could not be read"),
            ([], "no HS Codes"),
        ):
            with self.answers(answer, units):
                master_data.sync()
            status, text = self.settings()
            self.assertEqual(status, "Failed")
            self.assertIn(message, text)
            self.assertIn("Units: 1 at FBR", text)

    def test_started_by_a_system_manager(self):
        with patch("fbr_e_invoicing.master_data._enqueue_sync") as enqueue:
            master_data.start_sync()
            enqueue.assert_called_once()
            self.assertEqual(self.settings()[0], "Running")
            with patch("fbr_e_invoicing.master_data.get_company_with_token", return_value=None):
                self.assertRaisesRegex(frappe.ValidationError, "Enter a token", master_data.start_sync)
                master_data.sync_weekly()
            enqueue.assert_called_once()
            self.assertRaisesRegex(
                master_data.MasterDataError, "FBR sent no units", master_data.sync_uoms, [{"description": ""}]
            )
