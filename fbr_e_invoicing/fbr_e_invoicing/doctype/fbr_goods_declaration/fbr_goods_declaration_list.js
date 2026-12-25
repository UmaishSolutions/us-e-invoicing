// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

frappe.listview_settings["FBR Goods Declaration"] = {
	add_fields: ["direction"],
	get_indicator({ docstatus, direction }) {
		if (docstatus !== 1) return;
		return [__(direction), direction === "Import" ? "blue" : "green", `direction,=,${direction}`];
	},
};
