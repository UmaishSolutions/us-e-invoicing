// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

frappe.views.calendar["Tax Deadline"] = {
	field_map: {
		start: "due_date",
		end: "due_date",
		id: "name",
		title: "title",
		allDay: 1,
	},
	get_css_class({ status, due_date }) {
		if (status !== "Open") return status === "Done" ? "green" : "gray";
		const days = frappe.datetime.get_day_diff(due_date, frappe.datetime.get_today());
		if (days < 0) return "red";
		return days <= 7 ? "orange" : "blue";
	},
	get_events_method: "fbr_e_invoicing.api.fbr_deadlines.get_events",
};
