// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt
// {% include "fbr_e_invoicing/public/js/fbr_party.js" %}

// The last quarter that is over: the one that the next statement is about.
const fbr_quarter_start = moment().startOf("quarter").subtract(1, "quarter");

frappe.query_reports["FBR Withholding Statement"] = {
	filters: [
		{
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
			default: frappe.defaults.get_user_default("Company"),
			reqd: 1,
		},
		{
			fieldname: "from_date",
			label: __("From Date"),
			fieldtype: "Date",
			default: fbr_quarter_start.format("YYYY-MM-DD"),
			reqd: 1,
		},
		{
			fieldname: "to_date",
			label: __("To Date"),
			fieldtype: "Date",
			default: fbr_quarter_start.clone().endOf("quarter").format("YYYY-MM-DD"),
			reqd: 1,
		},
		{
			fieldname: "section",
			label: __("Section"),
			fieldtype: "Autocomplete",
			options: [
				"150",
				"151",
				"152",
				"153(1)(a)",
				"153(1)(b)",
				"153(1)(c)",
				"153(2)",
				"153(2A)",
				"154",
				"155",
				"156",
				"233",
				"236G",
				"236H",
			],
		},
		{
			fieldname: "party_type",
			label: __("Party Type"),
			fieldtype: "Select",
			options: "\nSupplier\nCustomer",
			async on_change(report) {
				const { party } = report.get_values();
				// Without a change of it, the report would not notice the new Party Type.
				if (party) await report.set_filter_value("party", "");
				else report.refresh();
			},
		},
		{
			fieldname: "party",
			label: __("Party"),
			fieldtype: "Dynamic Link",
			options: "party_type",
		},
		{
			fieldname: "only_to_check",
			label: __("Only Entries to Check"),
			fieldtype: "Check",
		},
	],
	formatter(value, row, column, data, default_formatter) {
		// The total line has no rate, but Frappe shows it as 0%.
		if (column.fieldname === "tax_rate" && !value) return "";
		if (column.fieldname === "filer_status") return fbr_e_invoicing.filer_badge(value);
		return default_formatter(value, row, column, data);
	},
	onload(report) {
		const get_period = () => {
			const { company, from_date, to_date, section, party_type, party } = report.get_values();
			return { company, from_date, to_date, section, party_type, party };
		};
		// Certificates of this period to which something was added after they were made.
		const show_changed = (certificates) =>
			frappe.msgprint({
				title: __("Certificates That Are No Longer Complete"),
				indicator: "orange",
				message: fbr_e_invoicing.stack(
					__(
						"What was withheld has changed since. Click Update on a draft. Cancel and amend what has been submitted."
					),
					fbr_e_invoicing.table(
						certificates.map((row) => [
							fbr_e_invoicing.link("FBR Withholding Certificate", row.name),
							fbr_e_invoicing.escape(row.party_name),
							fbr_e_invoicing.escape(row.documents.join(", ")),
						]),
						{ headings: [__("Certificate"), __("Name"), __("Documents to Look At")] }
					)
				),
				wide: true,
			});
		if (frappe.model.can_create("FBR Tax Deposit")) {
			report.page.add_inner_button(__("Enter Deposit"), async () => {
				const { company, section, from_date, to_date } = report.get_values();
				const open = await frappe.xcall("fbr_e_invoicing.api.fbr_withholding.get_open_deposit", {
					company,
					section,
					from_date,
					to_date,
				});
				frappe.new_doc("FBR Tax Deposit", { company, section, from_date, to_date, ...open });
			});
		}
		if (frappe.model.can_create("FBR Withholding Certificate")) {
			report.page.add_inner_button(__("Create Certificates"), () => {
				const args = get_period();
				frappe.confirm(
					__(
						"Create a draft for everybody from whom tax was withheld between {0} and {1}, one for each section?",
						[
							frappe.datetime.str_to_user(args.from_date),
							frappe.datetime.str_to_user(args.to_date),
						]
					),
					async () => {
						const { message } = await frappe.call({
							method: "fbr_e_invoicing.api.fbr_withholding.create_certificates",
							args,
							freeze: true,
							freeze_message: __("Creating certificates..."),
						});
						if (message.changed.length) show_changed(message.changed);
						if (!message.created.length) {
							if (message.changed.length) return;
							frappe.msgprint(
								__("There is nothing to certify, or everybody has a certificate already.")
							);
							return;
						}
						frappe.show_alert({
							message: message.left
								? __("Created: {0}. Left: {1}, click again.", [
										message.created.length,
										message.left,
								  ])
								: __("Created: {0}", [message.created.length]),
							indicator: "green",
						});
						frappe.set_route("List", "FBR Withholding Certificate", {
							company: args.company,
							docstatus: 0,
						});
					}
				);
			});
		}
	},
};
