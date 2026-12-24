// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

frappe.ui.form.on("FBR Withholding Certificate", {
	refresh(frm) {
		if (frm.doc.docstatus !== 0 || frm.is_new() || !frm.perm[0]?.write) return;
		if (frm.doc.not_deposited > 0) {
			frm.set_intro(
				__("Enter the deposits of this period before you submit: {0} has none yet.", [
					format_currency(frm.doc.not_deposited, frm.doc.currency),
				]),
				"orange"
			);
		}
		if (frm.doc.not_deposited > 0) {
			frm.add_custom_button(__("Enter Deposit"), async () => {
				const { company, section, from_date, to_date } = frm.doc;
				const open = await frappe.xcall("fbr_e_invoicing.api.fbr_withholding.get_open_deposit", {
					company,
					section,
					from_date,
					to_date,
				});
				frappe.new_doc("FBR Tax Deposit", { company, section, from_date, to_date, ...open });
			});
		}
		// The entries and deposits are read when the certificate is saved.
		frm.add_custom_button(__("Update"), () => {
			frm.dirty();
			frm.save();
		});
	},
	party_type(frm) {
		frm.set_value("party", "");
	},
});
