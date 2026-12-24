// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

frappe.listview_settings["FBR Sales Tax Return"] = {
	add_fields: ["filed_on", "paid_on", "balance_payable"],
	get_indicator(doc) {
		if (doc.docstatus !== 1) return;
		if (!doc.filed_on) return [__("Not Filed"), "orange", "docstatus,=,1|filed_on,is,not set"];
		if (doc.balance_payable > 0 && !doc.paid_on) {
			return [__("Not Paid"), "orange", "docstatus,=,1|paid_on,is,not set|balance_payable,>,0"];
		}
		return [__("Filed"), "green", "docstatus,=,1|filed_on,is,set"];
	},
	formatters: {
		from_date: (value) => (value ? moment(value).format("MMMM YYYY") : ""),
	},
};
