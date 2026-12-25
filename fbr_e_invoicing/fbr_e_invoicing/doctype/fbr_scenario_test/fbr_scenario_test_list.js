// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

// {% include "fbr_e_invoicing/public/js/fbr_actions.js" %}

Object.assign(fbr_e_invoicing, {
	// Those that the Company needs, by its Business Activity.
	get_test_cases(listview) {
		const dialog = new frappe.ui.Dialog({
			title: __("Get Test Cases"),
			fields: [
				{
					fieldname: "company",
					fieldtype: "Link",
					options: "Company",
					label: __("Company"),
					default: frappe.defaults.get_user_default("Company"),
					get_query: () => ({ filters: { custom_fbr_enabled: 1 } }),
					reqd: 1,
					description: __(
						"Its Business Activities and Sectors on the FBR tab decide which test cases FBR wants. Without them you get all 28."
					),
				},
			],
			primary_action_label: __("Get Them"),
			async primary_action({ company }) {
				dialog.hide();
				const count = await fbr_e_invoicing.call("fbr_scenarios.prepare_tests", { company }, " ");
				frappe.show_alert({ message: __("{0} test cases are ready.", [count]), indicator: "green" });
				listview.refresh();
			},
		});
		dialog.show();
	},

	async send_tests(rows) {
		let count = 0;
		for (const company of new Set(rows.map((row) => row.company))) {
			const names = rows.filter((row) => row.company === company).map((row) => row.name);
			count += await fbr_e_invoicing.call(
				"fbr_scenarios.send_tests",
				{ company, names },
				__("Preparing...")
			);
		}
		frappe.show_alert({ message: __("{0} test cases are on their way.", [count]), indicator: "blue" });
	},
});

frappe.listview_settings["FBR Scenario Test"] = {
	add_fields: ["status", "company"],

	get_indicator(doc) {
		const colors = {
			"Not Sent": "gray",
			Accepted: "green",
			Rejected: "red",
			"Could Not Be Sent": "orange",
		};
		return [__(doc.status), colors[doc.status], `status,=,${doc.status}`];
	},

	onload(listview) {
		if (!frappe.model.can_write("FBR Scenario Test")) return;
		listview.page.add_inner_button(__("Get Test Cases"), () => fbr_e_invoicing.get_test_cases(listview));
		listview.page.add_action_item(__("Send to the Sandbox"), async () => {
			await fbr_e_invoicing.send_tests(listview.get_checked_items());
			listview.clear_checked_items();
		});
	},
};
