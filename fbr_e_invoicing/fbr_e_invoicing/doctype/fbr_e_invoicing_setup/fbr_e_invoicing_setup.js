// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt
// {% include "fbr_e_invoicing/public/js/fbr_actions.js" %}

frappe.ui.form.on("FBR E-Invoicing Setup", {
	refresh(frm) {
		const [message, color] = {
			"Not Fetched": [__("HS Codes and units have not been fetched from FBR yet."), "orange"],
			Running: [__("HS Codes and units are being fetched from FBR."), "blue"],
			Failed: [__("HS Codes and units could not be fetched from FBR."), "red"],
		}[frm.doc.master_data_status] || ["", ""];
		const { copy_message } = frm.doc.__onload || {};
		if (copy_message) frm.dashboard.set_headline(copy_message, "red");
		else if (message) frm.dashboard.set_headline(message, color);
		// These change the whole site, so the server asks for the same role.
		frm.toggle_display(
			["fetch_master_data", "choose_print_formats"],
			frappe.user.has_role("System Manager")
		);
		if (!frappe.user.has_role("System Manager")) return;
		const label = __("Database Was Restored");
		if (copy_message) frm.add_custom_button(label, () => frm.events.note_restored_database(frm));
		else frm.page.add_menu_item(label, () => frm.events.note_restored_database(frm));
	},

	note_restored_database(frm) {
		const text = __(
			"Was this database restored from a backup, and does this site report your invoices from now on? Then the invoices that were waiting in the backup are not sent again: FBR may have them since. The FBR Dashboard lists them under Look Up in IRIS."
		);
		frappe.confirm(text, async () => {
			const count = await fbr_e_invoicing.call("fbr_setup.note_restored_database", {}, " ");
			frappe.show_alert({
				message: __("Invoices to look up in IRIS: {0}", [count]),
				indicator: "blue",
			});
			frm.reload_doc();
		});
	},

	// The answer arrives in the background and refreshes this form.
	async fetch_master_data(frm) {
		if (!(await fbr_e_invoicing.save_first(frm))) return;
		await frappe.call({ method: "fbr_e_invoicing.master_data.start_sync", freeze: true });
		frm.reload_doc();
	},

	async choose_print_formats() {
		const method = (name) => `fbr_e_invoicing.api.fbr_print_formats.${name}`;
		const { message: choices } = await frappe.call({ method: method("get_choices"), type: "GET" });
		const dialog = new frappe.ui.Dialog({
			title: __("Choose Print Formats"),
			fields: [
				{
					fieldname: "doctypes",
					fieldtype: "MultiCheck",
					label: __("Print these documents in the design of this app"),
					columns: 1,
					options: choices.documents.map(({ doctype, now, print_format }) => ({
						value: doctype,
						label:
							now === print_format
								? __("{0}: {1}, already in use", [__(doctype), print_format])
								: __("{0}: {1}, now {2}", [__(doctype), print_format, now || __("Standard")]),
						checked: 1,
					})),
				},
				{
					fieldname: "tills",
					fieldtype: "MultiCheck",
					label: __("POS Profiles without FBR's QR code. They get {0}.", [choices.receipt]),
					columns: 1,
					options: choices.tills.map(({ name, company }) => ({
						value: name,
						label: `${name} (${company})`,
						checked: 1,
					})),
					hidden: !choices.tills.length,
				},
			],
			primary_action_label: __("Use Selected"),
			async primary_action() {
				await frappe.call({
					method: method("use_print_formats"),
					args: {
						doctypes: dialog.fields_dict.doctypes.get_checked_options(),
						tills: choices.tills.length ? dialog.fields_dict.tills.get_checked_options() : [],
					},
					freeze: true,
				});
				dialog.hide();
				frappe.show_alert({ message: __("The print formats are in use."), indicator: "green" });
			},
		});
		dialog.show();
	},

	async setup_tax_accounts_templates() {
		const { message: result } = await frappe.call({
			method: "fbr_e_invoicing.pakistan_tax_setup.create_missing",
			freeze: true,
			freeze_message: __("Creating what is missing..."),
		});
		const get_list = (texts) =>
			`<ul class="mt-2">${texts
				.map((text) => `<li>${frappe.utils.escape_html(strip_html(text))}</li>`)
				.join("")}</ul>`;
		const created = Object.entries(result.created).map(([doctype, count]) => `${__(doctype)}: ${count}`);
		let message = !result.companies.length
			? __("There is no Company in Pakistan.")
			: created.length
			? __("Created:") + get_list(created)
			: __("Nothing was missing.");
		if (result.errors.length) message += __("Could not be created:") + get_list(result.errors);
		frappe.msgprint({
			title: __("Pakistan Tax Setup"),
			indicator: result.errors.length ? "orange" : "green",
			message,
		});
	},
});
