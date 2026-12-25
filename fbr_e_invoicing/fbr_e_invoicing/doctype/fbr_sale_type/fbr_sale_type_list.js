// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

frappe.listview_settings["FBR Sale Type"] = {
	add_fields: ["disabled"],
	filters: [["disabled", "=", 0]],
	get_indicator(doc) {
		return doc.disabled
			? [__("Disabled"), "gray", "disabled,=,1"]
			: [__("Enabled"), "blue", "disabled,=,0"];
	},
};
