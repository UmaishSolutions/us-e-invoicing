// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

frappe.listview_settings["FBR Logs"] = {
	add_fields: ["status", "sandbox"],

	get_indicator(doc) {
		const colors = {
			Success: "green",
			Invalid: "red",
			Error: "orange",
			Timeout: "orange",
			Edited: "blue",
		};
		const label = doc.sandbox ? __("{0} (Test)", [__(doc.status)]) : __(doc.status);
		return [label, colors[doc.status] || "gray", `status,=,${doc.status}`];
	},
};
