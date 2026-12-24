// The FBR part of the lists of Sales Invoices and POS Invoices.
// {% include "fbr_e_invoicing/public/js/fbr_actions.js" %}

Object.assign(fbr_e_invoicing, {
	// Adds to ERPNext's own list settings. Replacing them would drop its colors and actions.
	extend_invoice_list(doctype) {
		const settings = (frappe.listview_settings[doctype] = frappe.listview_settings[doctype] || {});
		if (settings.has_fbr) return;
		settings.has_fbr = true;

		settings.add_fields = [...(settings.add_fields || []), "custom_fbr_status", "custom_fbr_sandbox"];
		settings.formatters = {
			...settings.formatters,
			custom_fbr_status: (value, df, doc) =>
				fbr_e_invoicing.status_badge(value, doc.custom_fbr_sandbox),
		};

		const onload = settings.onload;
		settings.onload = function (listview) {
			if (onload) onload.call(this, listview);
			if (!frappe.model.can_submit(doctype)) return;
			listview.page.add_action_item(__("Post to FBR"), async () => {
				const names = listview.get_checked_items(true);
				await fbr_e_invoicing.post_many(names.map((name) => ({ doctype, name })));
				listview.clear_checked_items();
				listview.refresh();
			});
		};
	},
});
