// The FBR part of the forms and lists of Customers and Suppliers.
// {% include "fbr_e_invoicing/public/js/fbr_actions.js" %}

Object.assign(fbr_e_invoicing, {
	TAXPAYER_COLORS: { Active: "green", Inactive: "red", "Not Registered": "orange" },

	// Ask FBR now, instead of waiting for the weekly check.
	async check_taxpayers(doctype, names) {
		const result = await fbr_e_invoicing.call(
			"fbr_taxpayer.check_taxpayers",
			{ doctype, names },
			__("Asking FBR...")
		);
		if (result.queued) {
			frappe.show_alert({
				message: __("FBR is being asked about {0} of them in the background.", [result.queued]),
				indicator: "blue",
			});
			return;
		}
		const answers = {
			Active: __("Active taxpayer"),
			Inactive: __("Not on the Active Taxpayers List"),
			"Not Registered": __("Not registered for sales tax"),
			"": __("Has no NTN or CNIC"),
		};
		const rows = Object.entries(result.statuses).map(
			([name, status]) =>
				`${name}: ${answers[status ?? "-"] || __("FBR did not answer. Try again later.")}`
		);
		frappe.msgprint({ title: __("Taxpayer Status at FBR"), message: fbr_e_invoicing.list(rows) });
	},

	party_events: {
		refresh(frm) {
			if (frm.is_new() || !frm.perm[0]?.write) return;
			frm.add_custom_button(
				__("Check Taxpayer Status at FBR"),
				async () => {
					if (frm.is_dirty()) await frm.save();
					await fbr_e_invoicing.check_taxpayers(frm.doctype, [frm.doc.name]);
					frm.reload_doc();
				},
				__("Actions")
			);
		},
	},

	// Adds to the list settings of ERPNext.
	extend_party_list(doctype) {
		const settings = (frappe.listview_settings[doctype] = frappe.listview_settings[doctype] || {});
		if (settings.has_fbr) return;
		settings.has_fbr = true;
		settings.formatters = {
			...settings.formatters,
			custom_fbr_taxpayer_status: (value) =>
				value ? fbr_e_invoicing.pill(__(value), fbr_e_invoicing.TAXPAYER_COLORS[value]) : "",
		};
		const onload = settings.onload;
		settings.onload = function (listview) {
			if (onload) onload.call(this, listview);
			if (!frappe.model.can_write(doctype)) return;
			listview.page.add_action_item(__("Check Taxpayer Status at FBR"), async () => {
				await fbr_e_invoicing.check_taxpayers(doctype, listview.get_checked_items(true));
				listview.clear_checked_items();
				listview.refresh();
			});
		};
	},
});
