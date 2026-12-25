// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

// {% include "fbr_e_invoicing/public/js/fbr_provision.js" %}

frappe.ui.form.on("HS Code", {
	async refresh(frm) {
		frm.toggle_display("provisions_section", !frm.is_new());
		if (frm.is_new()) return;
		const { name } = frm.doc;
		const rows = await fbr_e_invoicing.call("fbr_provisions.find_provisions", { hs_code: name });
		if (frm.doc.name !== name) return;
		const $table = $(fbr_e_invoicing.provision_table(rows)).addClass("fbr-panel");
		frm.get_field("provisions_html").$wrapper.html($table);
	},
});
