// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

// {% include "fbr_e_invoicing/public/js/fbr_provision.js" %}

Object.assign(fbr_e_invoicing, {
	show_test_help(frm) {
		fbr_e_invoicing.show_sale_type_help(frm, {
			sale_type: "sale_type",
			schedule: "sro_schedule_no",
			serial: "sro_item_serial_no",
		});
	},

	// `method`: of `fbr_scenarios`. It works with what is saved.
	async call_for_test(frm, method, message) {
		if (!(await fbr_e_invoicing.save_first(frm))) return null;
		const result = await fbr_e_invoicing.call(`fbr_scenarios.${method}`, { name: frm.docname }, message);
		if (method !== "check_test") await frm.reload_doc();
		return result;
	},

	async send_test(frm) {
		await fbr_e_invoicing.call_for_test(frm, "send_test", __("Asking FBR..."));
		const { status } = frm.doc;
		const indicator = { Accepted: "green", Rejected: "red" }[status] || "orange";
		frappe.show_alert({ message: `${frm.doc.scenario_id}: ${__(status)}`, indicator });
	},

	async check_test(frm) {
		const result = await fbr_e_invoicing.call_for_test(frm, "check_test", __("Asking FBR..."));
		if (!result) return;
		fbr_e_invoicing.show_result(result, {
			title: __("FBR's Validation"),
			good: __("FBR's test system would accept this. It does not count until you send it."),
			bad: __("FBR's test system would not accept this:"),
		});
	},

	use_example(frm) {
		frappe.confirm(__("Replace what you have changed here with FBR's example?"), () =>
			fbr_e_invoicing.call_for_test(frm, "use_example", " ")
		);
	},
});

frappe.ui.form.on("FBR Scenario Test", {
	async refresh(frm) {
		fbr_e_invoicing.show_test_help(frm);
		if (frm.is_new()) return;
		const { name, company } = frm.doc;
		const { message } = await frappe.db.get_value("Company", company, "custom_fbr_mode");
		if (frm.doc.name !== name) return;
		if (message?.custom_fbr_mode === "Production") {
			frm.set_intro(__("{0} reports to FBR for real, so its tests are over.", [company]));
			return;
		}
		if (!frm.perm[0]?.write) return;
		frm.add_custom_button(__("Use FBR's Example"), () => fbr_e_invoicing.use_example(frm));
		frm.add_custom_button(__("Check Only"), () => fbr_e_invoicing.check_test(frm));
		frm.add_custom_button(
			frm.doc.status === "Not Sent" ? __("Send to the Sandbox") : __("Send Again"),
			() => fbr_e_invoicing.send_test(frm)
		);
	},
	sale_type: (frm) => fbr_e_invoicing.show_test_help(frm),
	sro_schedule_no: (frm) => fbr_e_invoicing.show_test_help(frm),
	sro_item_serial_no: (frm) => fbr_e_invoicing.show_test_help(frm),
});
