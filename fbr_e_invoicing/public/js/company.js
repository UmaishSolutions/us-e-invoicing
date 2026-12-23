frappe.ui.form.on("Company", {
	setup(frm) {
		frm.set_query("custom_fbr_advance_account", () => ({
			filters: {
				company: frm.doc.name,
				root_type: "Liability",
				is_group: 0,
				account_type: ["not in", ["Payable", "Receivable"]],
			},
		}));
	},
	refresh(frm) {
		if (frm.is_new() || !frm.doc.custom_fbr_enabled) return;
		frm.add_custom_button(
			__("Document Types at FBR"),
			async () => {
				const r = await frappe.call({
					method: "fbr_e_invoicing.api.fbr_reference.get_document_types",
					args: { company: frm.doc.name },
					freeze: true,
				});
				const types = (r.message || []).map(
					(row) => `<li>${frappe.utils.escape_html(row.label)}</li>`
				);
				frappe.msgprint({
					title: __("Document Types FBR Accepts Today"),
					message: types.length
						? `<ul>${types.join("")}</ul>`
						: __("FBR did not answer. Try again later."),
				});
			},
			__("FBR")
		);
	},
});
