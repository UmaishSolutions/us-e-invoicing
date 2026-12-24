// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt
// {% include "fbr_e_invoicing/public/js/fbr_actions.js" %}

frappe.query_reports["FBR Invoice Status"] = {
	filters: [
		{
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
			default: frappe.defaults.get_user_default("Company"),
			reqd: 1,
		},
		{
			fieldname: "from_date",
			label: __("From Date"),
			fieldtype: "Date",
			default: frappe.datetime.add_months(frappe.datetime.get_today(), -1),
			reqd: 1,
		},
		{
			fieldname: "to_date",
			label: __("To Date"),
			fieldtype: "Date",
			default: frappe.datetime.get_today(),
			reqd: 1,
		},
		{
			fieldname: "fbr_status",
			label: __("FBR Status"),
			fieldtype: "Select",
			options:
				"\nNot Posted\nValid\nInvalid\nError\nCancelled\nEdited\nReturn, Not Sent\nPaid in Advance\nNo Value\nAdvance, No Invoice",
		},
	],
	formatter(value, row, column, data, default_formatter) {
		const formatted = default_formatter(value, row, column, data);
		if (column.fieldname !== "fbr_status" || !data) return formatted;
		const color =
			{ Valid: "green", Invalid: "red", Error: "orange", "Advance, No Invoice": "orange" }[
				data.fbr_status
			] || "gray";
		return `<span class="indicator-pill ${color}">${formatted}</span>`;
	},
	...fbr_e_invoicing.report_with_ticks,
	onload(report) {
		if (!["Sales Invoice", "POS Invoice"].some((doctype) => frappe.model.can_submit(doctype))) return;
		report.page.add_inner_button(__("Post Selected to FBR"), async () => {
			const rows = fbr_e_invoicing.get_ticked_rows(report).filter((row) => row.can_post);
			if (!rows.length) {
				frappe.msgprint(__("Tick invoices that FBR does not have yet first."));
				return;
			}
			await fbr_e_invoicing.post_many(rows);
			report.refresh();
		});
	},
};
