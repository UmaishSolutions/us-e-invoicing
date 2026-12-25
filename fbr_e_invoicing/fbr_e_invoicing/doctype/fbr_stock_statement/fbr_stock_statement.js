// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

// {% include "fbr_e_invoicing/public/js/fbr_monthly.js" %}

frappe.ui.form.on("FBR Stock Statement", {
	...fbr_e_invoicing.MONTHLY_FORM,

	refresh(frm) {
		fbr_e_invoicing.show_statement(frm, {
			first: __("Save it, and it is filled in from your purchases, imports and stock of this month."),
			outdated: __(
				"Purchases or imports of this month were added or cancelled after it was filled in."
			),
			annexes: [
				["Annex-F", "Annex-F"],
				["Annex-H", "Annex-H"],
			],
			table: "items",
		});
	},
});
