// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

frappe.listview_settings["FBR Closing"] = {
	add_fields: ["result"],
	get_indicator(doc) {
		if (doc.docstatus !== 1) return;
		return [__(doc.result), doc.result === "Balanced" ? "green" : "orange", `result,=,${doc.result}`];
	},
};
