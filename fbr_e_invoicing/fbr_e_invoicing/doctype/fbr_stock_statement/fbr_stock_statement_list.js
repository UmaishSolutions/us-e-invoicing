// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

frappe.listview_settings["FBR Stock Statement"] = {
	formatters: {
		from_date: (value) => (value ? moment(value).format("MMMM YYYY") : ""),
	},
};
