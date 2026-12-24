// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

frappe.listview_settings["FBR Outlet"] = {
	add_fields: ["status"],
	get_indicator(doc) {
		return [__(doc.status), doc.status === "Ready" ? "green" : "orange", `status,=,${doc.status}`];
	},
};
