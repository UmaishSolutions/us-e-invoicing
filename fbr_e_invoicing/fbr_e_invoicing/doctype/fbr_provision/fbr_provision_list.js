// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

frappe.listview_settings["FBR Provision"] = {
	add_fields: ["disabled", "valid_from", "valid_until"],
	get_indicator(doc) {
		const today = frappe.datetime.get_today();
		if (doc.disabled) return [__("Not Suggested"), "gray", "disabled,=,1"];
		if (doc.valid_until && doc.valid_until < today) return [__("Ended"), "red", `valid_until,<,${today}`];
		if (doc.valid_from && doc.valid_from > today) {
			return [__("Later"), "orange", `valid_from,>,${today}`];
		}
		return [__("In Force"), "green", "disabled,=,0"];
	},
};
