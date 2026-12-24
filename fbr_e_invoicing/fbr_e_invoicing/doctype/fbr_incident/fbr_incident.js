// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt
// {% include "fbr_e_invoicing/public/js/fbr_actions.js" %}

// Stays open with what was typed when the server refuses.
function ask_and_run(title, fields, run) {
	const dialog = new frappe.ui.Dialog({
		title,
		fields,
		primary_action_label: __("Save"),
		async primary_action(values) {
			await run(values);
			dialog.hide();
		},
	});
	dialog.show();
}

frappe.ui.form.on("FBR Incident", {
	setup(frm) {
		frm.set_query("outlet", () => ({ filters: { company: frm.doc.company } }));
	},
	refresh(frm) {
		if (frm.is_new()) return;
		const run = async (method, args) => {
			if (!(await fbr_e_invoicing.save_first(frm))) return;
			await frm.call({ doc: frm.doc, method, args, freeze: true });
			await frm.reload_doc();
		};

		if (frm.doc.status === "Open") {
			const minutes = moment(frm.doc.report_by).diff(frappe.datetime.system_datetime(), "minutes");
			frm.dashboard.set_headline(
				minutes >= 120
					? __("Report this to FBR and the Commissioner within {0} hours.", [
							Math.floor(minutes / 60),
					  ])
					: minutes > 0
					? __("Report this to FBR and the Commissioner within {0} minutes.", [minutes])
					: __("The 24 hours to report this to FBR and the Commissioner are over. Report it now."),
				minutes > 360 ? "orange" : "red"
			);
			frm.add_custom_button(__("No Report Needed"), () =>
				ask_and_run(
					__("No Report Needed"),
					[
						{
							fieldname: "reason",
							fieldtype: "Small Text",
							label: __("Why No Report Is Needed"),
							reqd: 1,
						},
					],
					({ reason }) => run("set_no_report_needed", { reason })
				)
			);
		}
		frm.add_custom_button(
			frm.doc.status === "Reported" ? __("Send Updated Report") : __("Send Report by Email"),
			() =>
				frappe.confirm(
					__(
						"Email this report to FBR and the Commissioner now? The addresses are on the FBR tab of the Company."
					),
					() => run("send_report")
				),
			__("Report")
		);
		if (frm.doc.status !== "Reported") {
			frm.add_custom_button(
				__("Mark as Reported"),
				() =>
					ask_and_run(
						__("Mark as Reported"),
						[
							{
								fieldname: "reported_through",
								fieldtype: "Select",
								label: __("Reported Through"),
								options: ["PRAL Support Portal", "IRIS", "Letter", "Email", "Other"],
								default: "PRAL Support Portal",
								reqd: 1,
							},
							{
								fieldname: "reported_on",
								fieldtype: "Datetime",
								label: __("Reported On"),
								default: frappe.datetime.system_datetime(),
								reqd: 1,
							},
							{ fieldname: "reported_to", fieldtype: "Small Text", label: __("Reported To") },
							{
								fieldname: "report_reference",
								fieldtype: "Data",
								label: __("Case or Diary Number"),
							},
						],
						(values) => run("mark_as_reported", values)
					),
				__("Report")
			);
		}
	},
});
