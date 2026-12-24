// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

frappe.listview_settings["FBR Withholding Certificate"] = {
	add_fields: ["not_deposited", "is_duplicate"],
	has_indicator_for_draft: 1,
	get_indicator(doc) {
		if (doc.docstatus === 1) return [__("Issued"), "green", "docstatus,=,1"];
		if (doc.docstatus === 2) return [__("Cancelled"), "red", "docstatus,=,2"];
		return doc.not_deposited > 0
			? [__("No Deposit Yet"), "orange", "docstatus,=,0|not_deposited,>,0"]
			: [__("Ready to Issue"), "blue", "docstatus,=,0|not_deposited,=,0"];
	},
	onload(listview) {
		listview.page.add_inner_button(__("Withholding Statement"), () =>
			frappe.set_route("query-report", "FBR Withholding Statement")
		);
	},
};
