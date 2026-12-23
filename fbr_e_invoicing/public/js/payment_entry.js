// Rule 160 of the Sales Tax Rules: every advance payment gets its own invoice.
frappe.ui.form.on("Payment Entry", {
	refresh(frm) {
		const doc = frm.doc;
		if (!doc.__onload?.uses_fbr || doc.docstatus !== 1) return;
		if (doc.payment_type !== "Receive" || doc.party_type !== "Customer") return;
		const has_order = (doc.references || []).some(
			(row) => row.reference_doctype === "Sales Order" && row.allocated_amount > 0
		);
		if (!has_order && !(doc.unallocated_amount > 0)) return;

		const make = (args) =>
			frappe.model.open_mapped_doc({
				method: "fbr_e_invoicing.api.fbr_advance.make_advance_receipt_invoice",
				frm,
				args,
			});
		frm.add_custom_button(
			__("Advance Receipt Invoice"),
			() => {
				if (has_order) return make({});
				frappe.prompt(
					{
						fieldname: "sales_order",
						fieldtype: "Link",
						options: "Sales Order",
						label: __("Sales Order This Advance Was Paid For"),
						reqd: 1,
						get_query: () => ({
							filters: { customer: doc.party, company: doc.company, docstatus: 1 },
						}),
					},
					make,
					__("Advance Receipt Invoice")
				);
			},
			__("Create")
		);
	},
});
