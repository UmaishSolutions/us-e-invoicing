// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

// {% include "fbr_e_invoicing/public/js/fbr_actions.js" %}

frappe.listview_settings["FBR Queue"] = {
	add_fields: ["document_type", "document_name", "status", "failure_type"],

	get_indicator(doc) {
		if (doc.failure_type === "unconfirmed") {
			return [__("Look It Up in IRIS"), "red", "failure_type,=,unconfirmed"];
		}
		const colors = { Pending: "blue", Processing: "purple", Failed: "red" };
		return [__(doc.status), colors[doc.status], `status,=,${doc.status}`];
	},

	onload(listview) {
		listview.page.add_action_item(__("Send Now"), async () => {
			await fbr_e_invoicing.post_many(
				listview
					.get_checked_items()
					.map((row) => ({ doctype: row.document_type, name: row.document_name }))
			);
			listview.clear_checked_items();
			listview.refresh();
		});
	},
};
