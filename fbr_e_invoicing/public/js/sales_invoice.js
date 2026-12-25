// {% include "fbr_e_invoicing/public/js/fbr_invoice.js" %}
// {% include "fbr_e_invoicing/public/js/fbr_retail_price.js" %}

frappe.ui.form.on("Sales Invoice", fbr_e_invoicing.invoice_events);
fbr_e_invoicing.tax_retail_price("Sales Invoice");

Object.assign(fbr_e_invoicing, {
	// Goods that go abroad pass the customs: Annex-D of the sales tax return.
	async offer_export_declaration(frm) {
		const { name, docstatus, is_return, currency, company } = frm.doc;
		if (docstatus !== 1 || is_return || !frappe.model.can_create("FBR Goods Declaration")) return;
		const address = frm.doc.shipping_address_name || frm.doc.customer_address;
		const { message } = address ? await frappe.db.get_value("Address", address, "country") : {};
		const is_export = message?.country
			? message.country !== "Pakistan"
			: currency !== erpnext.get_currency(company);
		if (!is_export || frm.doc.name !== name) return;
		frm.add_custom_button(
			__("Goods Declaration"),
			() =>
				frappe.model.open_mapped_doc({
					method: "fbr_e_invoicing.api.fbr_customs.make_export_declaration",
					frm,
				}),
			__("Create")
		);
	},
});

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
		fbr_e_invoicing.offer_export_declaration(frm);
	},
});
