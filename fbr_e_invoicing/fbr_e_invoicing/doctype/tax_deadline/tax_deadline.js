// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

// What the law says, and the report with the figures: [text, report, more filters]
const ABOUT_DEADLINES = {
	"Sales Data (Annexes C and I)": [
		__(
			"The sales of a month and its debit and credit notes are submitted by the 10th of the next one, rule 18(3) of the Sales Tax Rules. Customers claim their input tax with this data."
		),
		"FBR Return Annexes",
		{ annex: "Annex-C" },
	],
	"Sales Tax Payment": [
		__("The sales tax of a month is paid by the 15th of the next one, rule 18 of the Sales Tax Rules."),
		"FBR Sales Tax Report",
		{ sales_tax_on: "Goods" },
	],
	"Sales Tax Return": [
		__("The return of a month is filed by the 18th of the next one, rule 18 of the Sales Tax Rules."),
		"FBR Sales Tax Report",
		{ sales_tax_on: "Goods" },
	],
	"Provincial Sales Tax Payment": [
		__("Usually by the 15th of the next month. Some provinces have other dates for some services."),
		"FBR Sales Tax Report",
		{ sales_tax_on: "Services" },
	],
	"Provincial Sales Tax Return": [
		__("Usually by the 18th of the next month. Some provinces have other dates for some services."),
		"FBR Sales Tax Report",
		{ sales_tax_on: "Services" },
	],
	"Withholding Statement": [
		__(
			"The statement of a quarter is filed by the 20th after it, section 165 of the Income Tax Ordinance."
		),
		"FBR Withholding Statement",
	],
	"Advance Income Tax": [
		__("Paid for each quarter before it is over, section 147 of the Income Tax Ordinance."),
	],
	"Income Tax Return": [
		__(
			"A Company whose tax year ends from January to June files by 31 December, everybody else by 30 September, section 118 of the Income Tax Ordinance."
		),
	],
};

const FBR_RETURN = "FBR Sales Tax Return";

async function open_return({ company, from_date }) {
	const { message } = await frappe.db.get_value(
		FBR_RETURN,
		{ company, from_date, docstatus: ["<", 2] },
		"name"
	);
	if (message?.name) frappe.set_route("Form", FBR_RETURN, message.name);
	else frappe.new_doc(FBR_RETURN, { company, from_date });
}

function mark_as_done(frm) {
	const dialog = new frappe.ui.Dialog({
		title: __("Mark as Done"),
		fields: [
			{
				fieldname: "done_on",
				fieldtype: "Date",
				label: __("Done On"),
				default: frappe.datetime.get_today(),
				reqd: 1,
			},
			{ fieldname: "reference_no", fieldtype: "Data", label: __("CPR or Acknowledgement No") },
			{
				fieldname: "amount",
				fieldtype: "Currency",
				label: __("Amount Paid"),
				options: frm.doc.currency,
			},
		],
		primary_action_label: __("Save"),
		async primary_action(values) {
			await frm.set_value({ status: "Done", amount: 0, reference_no: "", ...values });
			dialog.hide();
			await frm.save();
		},
	});
	dialog.show();
}

frappe.ui.form.on("Tax Deadline", {
	refresh(frm) {
		const [text, report, filters] = ABOUT_DEADLINES[frm.doc.obligation] || [];
		frm.set_intro(text || "");
		if (frm.is_new()) return;

		if (frm.doc.status === "Open") {
			frm.add_custom_button(__("Mark as Done"), () => mark_as_done(frm));
			frm.add_custom_button(__("Not Needed"), async () => {
				await frm.set_value("status", "Not Needed");
				await frm.save();
			});
		} else {
			frm.add_custom_button(__("Reopen"), async () => {
				await frm.set_value({ status: "Open", done_on: "", reference_no: "", amount: 0 });
				await frm.save();
			});
		}
		if (
			["Sales Tax Payment", "Sales Tax Return"].includes(frm.doc.obligation) &&
			frm.doc.from_date &&
			frm.doc.from_date <= frappe.datetime.get_today() &&
			frappe.model.can_read(FBR_RETURN)
		) {
			frm.add_custom_button(__("Open the Return"), () => open_return(frm.doc));
		}
		if (report && frm.doc.from_date && frm.doc.to_date) {
			frm.add_custom_button(__("Show the Figures"), () =>
				frappe.set_route("query-report", report, {
					company: frm.doc.company,
					from_date: frm.doc.from_date,
					to_date: frm.doc.to_date,
					...filters,
				})
			);
		}
	},
	obligation(frm) {
		frm.set_value("title", "");
	},
});
