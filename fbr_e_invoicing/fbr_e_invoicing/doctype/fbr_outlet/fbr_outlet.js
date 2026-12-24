// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

frappe.ui.form.on("FBR Outlet", {
	setup(frm) {
		frm.set_query("pos_profile", () => ({ filters: { company: frm.doc.company, disabled: 0 } }));
	},
	refresh(frm) {
		if (frm.is_new()) return;
		frm.set_intro(frm.doc.to_do, "orange");
		frm.add_custom_button(__("Print Signboard"), () => frm.print_doc());
		if (frm.doc.pos_profile && frappe.model.can_read("POS Invoice")) {
			frm.add_custom_button(__("Show Invoices"), () =>
				frappe.set_route("query-report", "FBR Invoice Status", {
					company: frm.doc.company,
					pos_profile: frm.doc.pos_profile,
				})
			);
		}
	},
	company(frm) {
		frm.set_value("pos_profile", "");
	},
});
