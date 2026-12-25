# Copyright (c) 2027, Umaish Solutions and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cstr

from fbr_e_invoicing.api.fbr_scenarios import NOT_SENT, fill_in_example, get_examples, get_test_name


class FBRScenarioTest(Document):
    """One of FBR's test cases for one Company: what is sent to the sandbox, and what it said last."""

    def autoname(self):
        self.name = get_test_name(self.company, self.scenario_id)

    def before_insert(self):
        self.scenario_id = cstr(self.scenario_id).strip().upper()
        if self.scenario_id not in get_examples():
            frappe.throw(_("FBR has no test case {0}. They go from SN001 to SN028.").format(self.scenario_id))
        self.status = NOT_SENT
        if not self.hs_code:
            fill_in_example(self)
