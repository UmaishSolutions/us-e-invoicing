// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt
// {% include "fbr_e_invoicing/public/js/fbr_party.js" %}

frappe.query_reports["FBR Taxpayer Status"] = {
	filters: [
		{
			fieldname: "party_type",
			label: __("Show"),
			fieldtype: "Select",
			options: [
				{ value: "Customer", label: __("Customers") },
				{ value: "Supplier", label: __("Suppliers") },
			],
			default: "Customer",
			reqd: 1,
		},
		{
			fieldname: "only_to_check",
			label: __("Only to Check"),
			fieldtype: "Check",
		},
	],

	...fbr_e_invoicing.report_with_ticks,

	formatter(value, row, column, data, default_formatter) {
		const color = {
			sales_tax: fbr_e_invoicing.TAXPAYER_COLORS,
			filer: fbr_e_invoicing.FILER_COLORS,
			registration: { Registered: "green", Unregistered: "orange" },
		}[column.fieldname]?.[value];
		return color ? fbr_e_invoicing.badge(__(value), color) : default_formatter(value, row, column, data);
	},

	onload(report) {
		if (!["Customer", "Supplier"].some((doctype) => frappe.model.can_write(doctype))) return;
		report.page.add_inner_button(__("Check Selected with FBR"), async () => {
			const names = fbr_e_invoicing.get_ticked_rows(report).map((row) => row.party);
			if (!names.length) {
				frappe.msgprint(__("Tick the ones that FBR shall be asked about first."));
				return;
			}
			await fbr_e_invoicing.check_taxpayers(report.get_filter_value("party_type"), names);
			report.refresh();
		});
	},
};
