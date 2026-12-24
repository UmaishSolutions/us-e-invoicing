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
			on_change(report) {
				// The report would keep the ticks on rows that are somebody else now.
				report.datatable?.rowmanager.checkAll(false);
				report.refresh();
			},
		},
		{
			fieldname: "only_to_check",
			label: __("Only to Check"),
			fieldtype: "Check",
		},
	],

	get_datatable_options(options) {
		return Object.assign(options, { checkboxColumn: true });
	},

	formatter(value, row, column, data, default_formatter) {
		const color = {
			sales_tax: fbr_e_invoicing.TAXPAYER_COLORS,
			filer: fbr_e_invoicing.FILER_COLORS,
			registration: { Registered: "green", Unregistered: "orange" },
		}[column.fieldname]?.[value];
		return color ? fbr_e_invoicing.pill(__(value), color) : default_formatter(value, row, column, data);
	},

	onload(report) {
		report.page.add_inner_button(__("Check Selected with FBR"), async () => {
			const rows = report.datatable?.rowmanager.getCheckedRows() || [];
			const names = rows.map((index) => report.data[index]?.party).filter(Boolean);
			if (!names.length) {
				frappe.msgprint(__("Tick the ones that FBR shall be asked about first."));
				return;
			}
			await fbr_e_invoicing.check_taxpayers(report.get_filter_value("party_type"), names);
			report.datatable.rowmanager.checkAll(false);
			report.refresh();
		});
	},
};
