// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

frappe.query_reports["FBR Input Tax Report"] = {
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
			// Last month: the one that the next sales tax return is about.
			default: frappe.datetime.add_months(frappe.datetime.month_start(), -1),
			reqd: 1,
		},
		{
			fieldname: "to_date",
			label: __("To Date"),
			fieldtype: "Date",
			default: frappe.datetime.add_days(frappe.datetime.month_start(), -1),
			reqd: 1,
		},
		{
			fieldname: "supplier",
			label: __("Supplier"),
			fieldtype: "Link",
			options: "Supplier",
		},
		{
			fieldname: "only_to_check",
			label: __("Only Invoices to Check"),
			fieldtype: "Check",
		},
	],
	formatter(value, row, column, data, default_formatter) {
		const formatted = default_formatter(value, row, column, data);
		if (!["taxpayer_status", "filer_status"].includes(column.fieldname) || !value) return formatted;
		const color = { Active: "green", Filer: "green", "Likely Non-Filer": "orange" }[value] || "red";
		return `<span class="indicator-pill ${color}">${formatted}</span>`;
	},
	onload(report) {
		report.page.add_inner_button(__("Compare with FBR's List"), () =>
			frappe.new_doc("FBR Comparison", {
				company: report.get_filter_value("company"),
				compare: "Purchases",
				from_date: report.get_filter_value("from_date"),
				to_date: report.get_filter_value("to_date"),
			})
		);
	},
};
