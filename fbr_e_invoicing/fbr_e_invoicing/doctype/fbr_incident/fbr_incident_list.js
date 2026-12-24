// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

frappe.listview_settings["FBR Incident"] = {
	add_fields: ["status", "report_by"],
	get_indicator(doc) {
		if (doc.status === "Open") {
			const late = doc.report_by < frappe.datetime.system_datetime();
			return [late ? __("Report Overdue") : __("Report Due"), late ? "red" : "orange", "status,=,Open"];
		}
		return [__(doc.status), doc.status === "Reported" ? "green" : "gray", `status,=,${doc.status}`];
	},
};
