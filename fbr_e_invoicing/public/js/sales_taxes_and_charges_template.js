// {% include "fbr_e_invoicing/public/js/fbr_ui.js" %}

const POS_FEE_METHOD = "fbr_e_invoicing.api.fbr_validation.get_pos_fee_row";

frappe.ui.form.on("Sales Taxes and Charges Template", {
	async refresh(frm) {
		// SRO 1006(I)/2021: retailers with integrated tills collect Rs 1 with each invoice.
		const { company, disabled } = frm.doc;
		if (!company || disabled || !frm.perm[0]?.write || !frappe.model.can_read("Company")) return;
		const { message } = await frappe.db.get_value("Company", company, "custom_fbr_enabled");
		if (!cint(message?.custom_fbr_enabled) || frm.doc.company !== company) return;
		frm.add_custom_button(__("Add POS Service Fee"), () => fbr_e_invoicing.add_pos_fee(frm));
	},
});

fbr_e_invoicing.add_pos_fee = async (frm) => {
	const row = await frappe.xcall(POS_FEE_METHOD, { company: frm.doc.company });
	if ((frm.doc.taxes || []).some(({ account_head }) => account_head === row.account_head)) {
		frappe.show_alert({ message: __("This template has the fee already."), indicator: "blue" });
		return;
	}
	frm.add_child("taxes", row);
	frm.refresh_field("taxes");
	frm.dirty();
	frappe.show_alert({
		message: __("Save this template, and choose it on the POS Profile of the integrated tills."),
		indicator: "blue",
	});
};
