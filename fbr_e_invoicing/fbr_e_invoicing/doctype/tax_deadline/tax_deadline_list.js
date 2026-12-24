// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

frappe.listview_settings["Tax Deadline"] = {
	add_fields: ["status", "due_date"],
	filters: [["status", "=", "Open"]],
	hide_name_column: true,
	get_indicator(doc) {
		if (doc.status !== "Open") {
			return [__(doc.status), doc.status === "Done" ? "green" : "gray", `status,=,${doc.status}`];
		}
		const today = frappe.datetime.get_today();
		const days = frappe.datetime.get_day_diff(doc.due_date, today);
		if (days < 0) return [__("Overdue"), "red", `status,=,Open|due_date,<,${today}`];
		if (days === 0) return [__("Due Today"), "orange", `status,=,Open|due_date,=,${today}`];
		if (days > 7) return [__("Open"), "blue", "status,=,Open"];
		const next_week = frappe.datetime.add_days(today, 7);
		return [__("Due Soon"), "orange", `status,=,Open|due_date,<=,${next_week}`];
	},
};
