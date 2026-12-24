// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

frappe.ui.form.on("FBR Tax Deposit", {
	refresh(frm) {
		if (frm.is_new()) return;
		frm.add_custom_button(__("Show What Was Withheld"), () =>
			frappe.set_route("query-report", "FBR Withholding Statement", {
				company: frm.doc.company,
				section: frm.doc.section,
				from_date: frm.doc.from_date,
				to_date: frm.doc.to_date,
				party_type: frm.doc.party_type,
				party: frm.doc.party,
			})
		);
	},
	party_type(frm) {
		frm.set_value("party", "");
	},
});
