// {% include "fbr_e_invoicing/public/js/fbr_invoice.js" %}
// {% include "fbr_e_invoicing/public/js/fbr_retail_price.js" %}

frappe.ui.form.on("Sales Invoice", fbr_e_invoicing.invoice_events);
fbr_e_invoicing.tax_retail_price("Sales Invoice");

// Advance receipt invoices
frappe.ui.form.on("Sales Invoice", {
	setup(frm) {
		frm.set_query("advance_invoice", "custom_fbr_advances", () => ({
			filters: {
				customer: frm.doc.customer,
				company: frm.doc.company,
				currency: frm.doc.currency,
				custom_fbr_is_advance: 1,
				is_return: 0,
				docstatus: 1,
			},
		}));
	},

	refresh(frm) {
		if (frm.doc.custom_fbr_is_advance) {
			frm.dashboard.add_indicator(__("Advance Receipt Invoice"), "blue");
		}
	},
});
