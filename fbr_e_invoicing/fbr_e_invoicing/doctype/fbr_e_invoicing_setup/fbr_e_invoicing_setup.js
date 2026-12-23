// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

frappe.ui.form.on("FBR E-Invoicing Setup", {
	refresh(frm) {
		const [message, color] = {
			"Not Fetched": [__("HS Codes and units have not been fetched from FBR yet."), "orange"],
			Running: [__("HS Codes and units are being fetched from FBR."), "blue"],
			Failed: [__("HS Codes and units could not be fetched from FBR."), "red"],
		}[frm.doc.master_data_status] || ["", ""];
		if (message) frm.dashboard.set_headline(message, color);
	},

	// The answer arrives in the background and refreshes this form.
	async fetch_master_data(frm) {
		if (frm.is_dirty()) await frm.save();
		await frappe.call({ method: "fbr_e_invoicing.master_data.start_sync", freeze: true });
		frm.reload_doc();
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
