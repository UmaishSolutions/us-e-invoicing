// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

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
			on_change(report) {
				report.set_filter_value("party", "");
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
		const formatted = default_formatter(value, row, column, data);
		if (column.fieldname === "filer_status" && value) {
			const color = { Filer: "green", "Likely Non-Filer": "orange" }[value] || "red";
			return `<span class="indicator-pill ${color}">${formatted}</span>`;
		}
		return formatted;
	},
	onload(report) {
		const get_period = () => {
			const { company, from_date, to_date, section, party_type, party } = report.get_values();
			return { company, from_date, to_date, section, party_type, party };
		};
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
						if (!message.created.length) {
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
