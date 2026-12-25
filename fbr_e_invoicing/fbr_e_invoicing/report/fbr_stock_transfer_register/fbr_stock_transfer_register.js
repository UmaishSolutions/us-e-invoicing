// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt
// {% include "fbr_e_invoicing/public/js/fbr_ui.js" %}

frappe.query_reports["FBR Stock Transfer Register"] = {
	filters: [
		{
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
			default: frappe.defaults.get_user_default("Company"),
			reqd: 1,
			get_query: () => ({ filters: { custom_fbr_enabled: 1 } }),
		},
		{
			fieldname: "from_date",
			label: __("From Date"),
			fieldtype: "Date",
			default: frappe.datetime.month_start(),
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
			fieldname: "warehouse",
			label: __("Warehouse"),
			fieldtype: "Link",
			options: "Warehouse",
			get_query: () => ({
				filters: { company: frappe.query_report.get_filter_value("company"), is_group: 0 },
			}),
		},
		{
			fieldname: "only_to_check",
			label: __("Only to Check"),
			fieldtype: "Check",
		},
	],

	formatter(value, row, column, data, default_formatter) {
		const colors = {
			"No Note": "red",
			"In Transit": "orange",
			Received: "green",
			"Received with Difference": "red",
		};
		return column.fieldname === "status" && colors[value]
			? fbr_e_invoicing.badge(__(value), colors[value])
			: default_formatter(value, row, column, data);
	},
};
