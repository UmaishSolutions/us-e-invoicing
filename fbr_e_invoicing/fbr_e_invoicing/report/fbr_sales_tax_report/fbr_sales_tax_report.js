// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

frappe.query_reports["FBR Sales Tax Report"] = {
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
			fieldname: "province",
			label: __("Province of the Buyer"),
			fieldtype: "Link",
			options: "Province",
		},
		{
			fieldname: "customer",
			label: __("Customer"),
			fieldtype: "Link",
			options: "Customer",
		},
		{
			fieldname: "fbr_status",
			label: __("FBR Status"),
			fieldtype: "Select",
			options:
				"\nNot Posted\nValid\nInvalid\nError\nCancelled\nEdited\nReturn, Not Sent\nPaid in Advance\nNo Value\nNot for FBR",
		},
		{
			fieldname: "report_status",
			label: __("Invoices"),
			fieldtype: "Select",
			options: "Submitted\nDraft\nCancelled",
			default: "Submitted",
		},
	],
	formatter(value, row, column, data, default_formatter) {
		const formatted = default_formatter(value, row, column, data);
		if (column.fieldname !== "fbr_status" || !data || !data.fbr_status) return formatted;
		const color = { Valid: "green", Invalid: "red", Error: "orange" }[data.fbr_status] || "gray";
		return `<span class="indicator-pill ${color}">${formatted}</span>`;
	},
};
