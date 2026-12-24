// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

// {% include "fbr_e_invoicing/public/js/fbr_actions.js" %}

frappe.ui.form.on("FBR Queue", {
	refresh(frm) {
		const { document_type, document_name, status, failure_type } = frm.doc;
		const unconfirmed = failure_type === "unconfirmed";
		if (unconfirmed) {
			frm.dashboard.set_headline(
				__(
					"FBR may have this invoice, but its answer was lost. Look it up in IRIS. If it is there, record its number. If not, send it again, or click Not in IRIS to correct or cancel it first."
				),
				"red"
			);
		}

		// An invoice that FBR has answered leaves the queue, and this form with it.
		const open_invoice = () => frappe.set_route("Form", document_type, document_name);
		frm.add_custom_button(__("Open Invoice"), open_invoice);
		if (status === "Processing" || !frappe.model.can_submit(document_type)) return;
		frm.add_custom_button(__("Record FBR Invoice Number"), () =>
			fbr_e_invoicing.record_number(document_type, document_name, open_invoice)
		);
		if (unconfirmed) {
			frm.add_custom_button(__("Not in IRIS"), () =>
				frappe.confirm(
					__("Have you looked up {0} in IRIS, and FBR does not have it?", [
						fbr_e_invoicing.bold(document_name),
					]),
					async () => {
						await fbr_e_invoicing.call(
							"fbr_queue.note_not_at_fbr",
							{ doctype: document_type, docname: document_name },
							" "
						);
						open_invoice();
					}
				)
			);
		}
		frm.add_custom_button(unconfirmed ? __("Send Again") : __("Send Now"), async () => {
			if (await fbr_e_invoicing.post(document_type, document_name)) open_invoice();
		});
	},
});
