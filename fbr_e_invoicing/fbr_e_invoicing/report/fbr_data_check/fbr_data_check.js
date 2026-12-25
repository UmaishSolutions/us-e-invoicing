// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt
// {% include "fbr_e_invoicing/public/js/fbr_provision.js" %}

// Frappe answers right away for fewer than 20 documents. More are done in the background, without
// a word about those that could not be saved.
const FBR_BATCH = 19;

const FBR_BULK_ITEM = {
	doctype: "Item",
	fields: () => [
		{
			fieldname: "custom_hs_code",
			fieldtype: "Link",
			options: "HS Code",
			label: __("HS Code"),
		},
		{
			fieldname: "custom_sale_type",
			fieldtype: "Link",
			options: "FBR Sale Type",
			label: __("Sale Type"),
		},
		{
			fieldname: "custom_fbr_rate",
			fieldtype: "Data",
			label: __("FBR Rate"),
			description: __("Only for rates that are not a plain percentage, in FBR's words."),
		},
		{
			fieldname: "custom_fbr_sro_schedule_no",
			fieldtype: "Data",
			label: __("SRO / Schedule No"),
		},
		{
			fieldname: "custom_fbr_sro_item_serial_no",
			fieldtype: "Data",
			label: __("SRO Item Serial No"),
		},
	],
};

// What can be set for all chosen rows at once.
const FBR_BULK_FIELDS = {
	Items: FBR_BULK_ITEM,
	"Sale Types": FBR_BULK_ITEM,
	Customers: {
		doctype: "Customer",
		fields: () => [
			{
				fieldname: "custom_province",
				fieldtype: "Link",
				options: "Province",
				label: __("Province"),
			},
			{
				fieldname: "custom_fbr_registration_type",
				fieldtype: "Select",
				options: "\nRegistered\nUnregistered",
				label: __("FBR Registration"),
			},
		],
	},
};

frappe.query_reports["FBR Data Check"] = {
	filters: [
		{
			fieldname: "check_for",
			label: __("Check"),
			fieldtype: "Select",
			options: "Items\nSale Types\nCustomers\nTax Templates",
			default: "Items",
			reqd: 1,
		},
		{
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
			default: frappe.defaults.get_user_default("Company"),
			reqd: 1,
		},
		{
			fieldname: "item_group",
			label: __("Item Group"),
			fieldtype: "Link",
			options: "Item Group",
			depends_on: "eval:['Items', 'Sale Types'].includes(doc.check_for)",
		},
	],
	...fbr_e_invoicing.report_with_ticks,
	onload(report) {
		if (
			!Object.keys(FBR_BULK_FIELDS).some((name) =>
				frappe.model.can_write(FBR_BULK_FIELDS[name].doctype)
			)
		)
			return;
		report.page.add_inner_button(__("Fill In for Selected"), () => fbr_fill_in(report));
	},
};

function fbr_fill_in(report) {
	const target = FBR_BULK_FIELDS[report.get_filter_value("check_for")];
	if (!target) {
		frappe.msgprint(__("These are changed one at a time. Open the one that you want to correct."));
		return;
	}
	const rows = fbr_e_invoicing.get_ticked_rows(report);
	if (!rows.length) {
		frappe.msgprint(__("Tick the rows to fill in first."));
		return;
	}
	const names = rows.map((row) => row.name);
	// Where the law says the same about all of them, its values only need a look.
	const { provision, law } = rows[0];
	const is_same = law && rows.every((row) => row.provision === provision);
	const values_of_law = is_same ? fbr_e_invoicing.get_item_values(law) : {};
	const notes = [
		__("Rows selected: {0}.", [names.length]),
		is_same && __("These are the values of {0}. Read its conditions first.", [provision]),
		__("Fields left empty here are not changed."),
	];
	const dialog = new frappe.ui.Dialog({
		title: __("Fill In for Selected"),
		fields: [
			{
				fieldtype: "HTML",
				options: `<p class="text-muted">${notes
					.filter(Boolean)
					.map(fbr_e_invoicing.escape)
					.join(" ")}</p>`,
			},
			...target.fields().map((field) => ({ ...field, default: values_of_law[field.fieldname] })),
		],
		primary_action_label: __("Fill In"),
		async primary_action(values) {
			const data = Object.fromEntries(Object.entries(values).filter(([, value]) => value));
			if (!Object.keys(data).length) return;
			dialog.hide();
			// Frappe's own bulk edit: it checks permissions and saves every document.
			const failed = [];
			for (let start = 0; start < names.length; start += FBR_BATCH) {
				const r = await frappe.call({
					method: "frappe.desk.doctype.bulk_update.bulk_update.submit_cancel_or_update_docs",
					args: {
						doctype: target.doctype,
						docnames: names.slice(start, start + FBR_BATCH),
						action: "update",
						data,
					},
					freeze: true,
					freeze_message: __("Filling in {0} of {1}...", [
						Math.min(start + FBR_BATCH, names.length),
						names.length,
					]),
				});
				failed.push(...(r.message || []));
			}
			report.refresh();
			if (failed.length) {
				frappe.msgprint({
					title: __("Not Changed"),
					indicator: "orange",
					message: __("Open these and see what else they need: {0}", [
						failed
							.map((name) =>
								frappe.utils.get_form_link(
									target.doctype,
									name,
									true,
									frappe.utils.escape_html(name)
								)
							)
							.join(", "),
					]),
				});
			}
		},
	});
	dialog.show();
}
