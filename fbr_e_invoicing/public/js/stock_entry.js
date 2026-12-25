frappe.ui.form.on("Stock Entry", {
	refresh(frm) {
		// Sales Tax General Order 25 of 2026: goods between two premises travel with a note.
		const { docstatus, purpose, items } = frm.doc;
		const moves_goods = (items || []).some((row) => row.s_warehouse && row.t_warehouse);
		if (
			frm.is_new() ||
			docstatus > 1 ||
			!moves_goods ||
			!["Material Transfer", "Material Transfer for Manufacture"].includes(purpose) ||
			!frappe.model.can_create("FBR Stock Transfer Note")
		) {
			return;
		}
		frm.add_custom_button(
			__("Stock Transfer Note"),
			() =>
				frappe.model.open_mapped_doc({
					method: "fbr_e_invoicing.api.fbr_stock_transfer.make_stock_transfer_note",
					frm,
				}),
			__("Create")
		);
	},
});
