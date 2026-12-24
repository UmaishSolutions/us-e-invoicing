// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt
// {% include "fbr_e_invoicing/public/js/fbr_party.js" %}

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
			fieldname: "layout",
			label: __("Layout"),
			fieldtype: "Select",
			// The columns of the sales tax return, SRO 2271(I)/2026.
			options: "\nAnnex-A",
		},
		{
			fieldname: "only_to_check",
			label: __("Only Invoices to Check"),
			fieldtype: "Check",
		},
		{
			fieldname: "only_withheld",
			label: __("Only with Sales Tax Withheld"),
			fieldtype: "Check",
		},
	],
	formatter(value, row, column, data, default_formatter) {
		if (column.fieldname === "taxpayer_status") return fbr_e_invoicing.sales_tax_badge(value);
		if (column.fieldname === "filer_status") return fbr_e_invoicing.filer_badge(value);
		return default_formatter(value, row, column, data);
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
