// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

frappe.listview_settings["FBR Stock Transfer Note"] = {
	add_fields: ["status"],
	get_indicator({ status }) {
		const colors = { "In Transit": "orange", Received: "green", "Received with Difference": "red" };
		if (colors[status]) return [__(status), colors[status], `status,=,${status}`];
	},
};
