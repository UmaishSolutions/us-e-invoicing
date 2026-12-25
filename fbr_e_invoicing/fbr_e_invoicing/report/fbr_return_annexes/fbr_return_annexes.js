// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

frappe.query_reports["FBR Return Annexes"] = {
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
			fieldname: "annex",
			label: __("Annex"),
			fieldtype: "Select",
			options: [
				{ value: "Annex-A", label: __("{0}: Purchases", ["Annex-A"]) },
				{ value: "Annex-B", label: __("{0}: Imports", ["Annex-B"]) },
				{ value: "Annex-C", label: __("{0}: Sales", ["Annex-C"]) },
				{ value: "Annex-C1", label: __("{0}: Payments Received", ["Annex-C1"]) },
				{ value: "Annex-D", label: __("{0}: Exports", ["Annex-D"]) },
				{ value: "Annex-E", label: __("{0}: Excise Duty", ["Annex-E"]) },
				{ value: "Annex-E1", label: __("{0}: Excise Duty on Natural Gas", ["Annex-E1"]) },
				{ value: "Annex-F", label: __("{0}: Carried Forward", ["Annex-F"]) },
				{ value: "Annex-G", label: __("{0}: Arrears", ["Annex-G"]) },
				{ value: "Annex-H", label: __("{0}: Use of Inputs", ["Annex-H"]) },
				{ value: "Annex-H1", label: __("{0}: Stock", ["Annex-H1"]) },
				{ value: "Annex-I", label: __("{0}: Debit and Credit Notes", ["Annex-I"]) },
				{ value: "Annex-J", label: __("{0}: Production", ["Annex-J"]) },
				{ value: "Annex-K", label: __("{0}: Steel", ["Annex-K"]) },
				{ value: "Annex-K Part B", label: __("{0}: Ship Breaking", ["Annex-K, Part B"]) },
				{ value: "Annex-K Ships", label: __("{0}: Ships", ["Annex-K, Part B"]) },
				{ value: "Annex-L", label: __("{0}: Petroleum Levy", ["Annex-L"]) },
				{ value: "Annex-P", label: __("{0}: Services by Province", ["Annex-P"]) },
			],
			default: "Annex-A",
			reqd: 1,
		},
	],

	formatter(value, row, column, data, default_formatter) {
		// Quantities in different units have no sum. Frappe would show 0 in the row of the totals.
		if (column.disable_total && !data) return "";
		// Annex-K has quantities and rupees in the same column.
		const format = data?.is_money && column.fieldtype === "Float" ? { ...column, precision: 2 } : column;
		return default_formatter(value, row, format, data);
	},
};
