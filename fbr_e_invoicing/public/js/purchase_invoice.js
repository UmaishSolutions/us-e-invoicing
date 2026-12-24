// {% include "fbr_e_invoicing/public/js/fbr_actions.js" %}

Object.assign(fbr_e_invoicing, {
	// The choice only means something in a Company that withholds sales tax.
	async show_withholding_choice(frm) {
		const { company } = frm.doc;
		const { message } = company
			? await frappe.db.get_value("Company", company, "custom_fbr_withhold_sales_tax")
			: {};
		if (frm.doc.company !== company) return;
		const is_used = cint(message?.custom_fbr_withhold_sales_tax);
		const is_return = frm.doc.is_return && frm.doc.return_against;
		frm.toggle_display("custom_fbr_sales_tax_withholding", Boolean(is_used && !is_return));
	},
});

frappe.ui.form.on("Purchase Invoice", {
	refresh(frm) {
		fbr_e_invoicing.show_withholding_choice(frm);
		if (frm.doc.docstatus === 1 && frm.doc.custom_fbr_sales_tax_withheld_as) {
			frm.add_custom_button(
				__("Sales Tax Certificate"),
				() =>
					frappe.utils.print(
						frm.doctype,
						frm.docname,
						"FBR Sales Tax Certificate",
						"",
						frm.doc.language
					),
				__("View")
			);
		}
	},
	company: (frm) => fbr_e_invoicing.show_withholding_choice(frm),
	is_return: (frm) => fbr_e_invoicing.show_withholding_choice(frm),
});
