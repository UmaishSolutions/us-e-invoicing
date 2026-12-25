// {% include "fbr_e_invoicing/public/js/fbr_rate.js" %}
// {% include "fbr_e_invoicing/public/js/fbr_provision.js" %}

Object.assign(fbr_e_invoicing, {
	show_item_help(frm) {
		fbr_e_invoicing.show_sale_type_help(frm, {
			sale_type: "custom_sale_type",
			schedule: "custom_fbr_sro_schedule_no",
			serial: "custom_fbr_sro_item_serial_no",
		});
	},

	// An HS Code or Sale Type that FBR did not accept is corrected on the item once, and from
	// there on all invoices that were rejected because of it.
	async correct_rejected(frm) {
		if (!(await fbr_e_invoicing.save_first(frm))) return;
		const { name: item_code, custom_hs_code, custom_sale_type } = frm.doc;
		const { invoices, total } = await fbr_e_invoicing.call(
			"fbr_rejection.get_rejected_invoices",
			{ item_code },
			" "
		);
		if (!total) {
			frappe.msgprint({
				title: __("Correct Rejected Invoices"),
				message: __("No rejected invoice has another HS Code or Sale Type for this item."),
			});
			return;
		}
		const text = __(
			"FBR rejected these invoices. In the rows of this item they get the HS Code {0} and the Sale Type {1}. Then they are sent again.",
			[fbr_e_invoicing.bold(custom_hs_code), fbr_e_invoicing.bold(custom_sale_type)]
		);
		const more =
			total > invoices.length &&
			__("These are the {0} oldest of {1}. Do the same again for the others.", [
				invoices.length,
				total,
			]);
		const table = fbr_e_invoicing.table(
			invoices.map((row) => [
				`${fbr_e_invoicing.link(row.doctype, row.name)}
				<div class="fbr-note">${frappe.datetime.str_to_user(row.posting_date)}</div>`,
				fbr_e_invoicing.escape(row.customer_name),
				fbr_e_invoicing.as_html(row.message),
			])
		);
		const dialog = new frappe.ui.Dialog({
			title: __("Correct Rejected Invoices"),
			size: "large",
			fields: [{ fieldtype: "HTML", options: fbr_e_invoicing.stack(text, more, table) }],
			primary_action_label: __("Correct and Send Again"),
			async primary_action() {
				dialog.hide();
				const result = await fbr_e_invoicing.call(
					"fbr_rejection.correct_rejected_invoices",
					{ item_code },
					__("Correcting the invoices...")
				);
				fbr_e_invoicing.show_queued(result);
			},
		});
		dialog.show();
	},
});

frappe.ui.form.on("Item", {
	refresh(frm) {
		const { custom_hs_code, custom_sale_type } = frm.doc;
		fbr_e_invoicing.show_item_help(frm);
		if (frm.perm[0]?.write) {
			frm.add_custom_button(
				__("Find Sale Type"),
				() =>
					fbr_e_invoicing.find_sale_type({
						hs_code: frm.doc.custom_hs_code,
						text: frm.doc.item_name,
						apply: (values) => frm.set_value(values),
					}),
				__("FBR")
			);
		}
		if (frm.is_new() || !custom_sale_type) return;
		if (frm.perm[0]?.write) {
			frm.add_custom_button(
				__("Rate and SRO"),
				() =>
					fbr_e_invoicing.choose_rate({
						company: frappe.defaults.get_user_default("Company"),
						targets: [{ label: frm.doc.name, sale_type: custom_sale_type }],
						apply: (_index, values) => frm.set_value(values),
					}),
				__("FBR")
			);
		}
		if (custom_hs_code && ["Sales Invoice", "POS Invoice"].some(frappe.model.can_submit)) {
			frm.add_custom_button(
				__("Correct Rejected Invoices"),
				() => fbr_e_invoicing.correct_rejected(frm),
				__("FBR")
			);
		}
	},
	custom_sale_type: (frm) => fbr_e_invoicing.show_item_help(frm),
	custom_fbr_sro_schedule_no: (frm) => fbr_e_invoicing.show_item_help(frm),
	custom_fbr_sro_item_serial_no: (frm) => fbr_e_invoicing.show_item_help(frm),
});
