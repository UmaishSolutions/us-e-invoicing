// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

// {% include "fbr_e_invoicing/public/js/fbr_monthly.js" %}

frappe.ui.form.on("FBR Sales Tax Return", {
	...fbr_e_invoicing.MONTHLY_FORM,

	setup(frm) {
		fbr_e_invoicing.MONTHLY_FORM.setup(frm);
		frm.set_query("payable_account", () => ({
			filters: { company: frm.doc.company, is_group: 0, root_type: "Liability" },
		}));
	},

	refresh(frm) {
		// The table with the same rows is easier to read. This one is for exports.
		frm.toggle_display("lines", false);
		if (frm.is_new()) {
			frm.set_intro(
				__("Save it, and the rows of form STR-7 are calculated from your invoices of this month.")
			);
			frm.toggle_display("to_check", false);
			frm.get_field("lines_html").$wrapper.empty();
			return;
		}
		fbr_e_invoicing.show_return_state(frm);
		fbr_e_invoicing.show_notes(frm);
		fbr_e_invoicing.show_return_rows(frm);
		fbr_e_invoicing.add_return_buttons(frm);
	},
});

frappe.ui.form.on("FBR Sales Tax Return Adjustment", {
	row(frm, cdt, cdn) {
		const { row } = frappe.get_doc(cdt, cdn);
		const line = (frm.doc.lines || []).find((other) => other.row === row);
		frappe.model.set_value(cdt, cdn, "description", line?.description || "");
	},
});

Object.assign(fbr_e_invoicing, {
	RETURN_TOTALS: ["5", "8", "15", "17", "32", "35", "37"],

	show_return_state(frm) {
		const { docstatus, filed_on, paid_on, balance_payable } = frm.doc;
		if (docstatus === 2) return;
		const is_open = balance_payable > 0 && !paid_on;
		if (frm.doc.__onload?.is_outdated) {
			const text = __(
				"Invoices, declarations or statements of this month were added, changed or cancelled after it was calculated."
			);
			const advice = docstatus
				? __("If the return is wrong now, revise it at FBR as well: cancel and amend it here.")
				: __("Use Calculate Again.");
			frm.set_intro(`${text} ${advice}`, "orange");
		} else if (!docstatus) {
			frm.set_intro(
				__("Compare it with what FBR's portal has calculated, and submit it once the two agree.")
			);
		} else if (!filed_on) {
			frm.set_intro(__("File the return on FBR's portal, and enter here when that was done."), "blue");
		} else if (is_open) {
			frm.set_intro(__("The return is filed, but not paid."), "orange");
		} else {
			frm.set_intro(__("The return is filed and settled."), "green");
		}
	},

	show_return_rows(frm) {
		const { escape, RETURN_TOTALS } = fbr_e_invoicing;
		const COLUMNS = {
			gross_value: __("Gross Value"),
			taxable_value: __("Taxable Value"),
			sales_tax: __("Sales Tax"),
		};
		const money = (amount) => (amount ? format_currency(amount, frm.doc.currency) : "–");
		const lines = frm.doc.lines || [];
		const is_used = (line) =>
			RETURN_TOTALS.includes(line.row) ||
			Object.keys(COLUMNS).some((column) => Math.abs(line[column]) >= 0.01);
		const draw_section = (section, listed) => {
			// What is paid has no value next to it.
			const columns = Object.keys(COLUMNS).filter(
				(column) => column === "sales_tax" || listed.some((line) => line[column])
			);
			const rows = listed.map((line) => {
				const amounts = columns.map((column) => money(line[column]));
				const cells = [escape(line.row), escape(line.description), ...amounts];
				const is_total = RETURN_TOTALS.includes(line.row);
				return is_total ? cells.map((cell) => `<strong>${cell}</strong>`) : cells;
			});
			return fbr_e_invoicing.table(rows, {
				headings: [__("Row"), escape(section), ...columns.map((column) => COLUMNS[column])],
				numbers: columns.map((_column, index) => index + 2),
			});
		};
		const draw = (listed) =>
			[...new Set(listed.map((line) => line.section))].map((section) =>
				draw_section(
					section,
					listed.filter((line) => line.section === section)
				)
			);
		const $wrapper = frm.get_field("lines_html").$wrapper.empty();
		const used = lines.filter(is_used);
		const $rows = $(`<div class="fbr-panel"></div>`).appendTo($wrapper);
		const show = (listed) => $rows.html(fbr_e_invoicing.stack(...draw(listed)));
		show(used);
		if (used.length === lines.length) return;
		let shows_all = false;
		const $button = fbr_e_invoicing
			.button({
				label: __("Show Empty Rows"),
				onclick: () => {
					shows_all = !shows_all;
					show(shows_all ? lines : used);
					$button.text(shows_all ? __("Hide Empty Rows") : __("Show Empty Rows"));
				},
			})
			.appendTo($(`<div class="fbr-panel"></div>`).appendTo($wrapper));
	},

	add_return_buttons(frm) {
		const { company, from_date, to_date, docstatus, filed_on, paid_on, balance_payable } = frm.doc;
		const period = { company, from_date, to_date };
		const entry = frm.doc.__onload?.journal_entry;
		const show = (label, ...route) =>
			frm.add_custom_button(label, () => frappe.set_route(...route), __("Show"));
		show(__("Sales"), "query-report", "FBR Sales Tax Report", { ...period, layout: "Annex-C" });
		show(__("Purchases"), "query-report", "FBR Input Tax Report", { ...period, layout: "Annex-A" });
		show(__("Annexes"), "query-report", "FBR Return Annexes", { ...period, annex: "Annex-B" });
		for (const { doctype, label, name } of frm.doc.__onload?.statements || []) {
			if (name) show(label, "Form", doctype, name);
			else if (frappe.model.can_create(doctype)) {
				const open_new = () => frappe.new_doc(doctype, { company, from_date });
				frm.add_custom_button(label, open_new, __("Create"));
			}
		}
		if (entry) show(__("Journal Entry"), "Form", "Journal Entry", entry);

		const may_write = frm.perm[0]?.write;
		if (docstatus === 0 && may_write) {
			frm.add_custom_button(__("Calculate Again"), async () => {
				frm.dirty();
				await frm.save();
			});
		}
		if (docstatus !== 1) return;
		if (frm.doc.__onload?.can_book && frappe.model.can_create("Journal Entry")) {
			frm.add_custom_button(__("Create Journal Entry"), () =>
				frappe.model.open_mapped_doc({
					method: "fbr_e_invoicing.api.fbr_return.make_journal_entry",
					frm,
				})
			);
		}
		const is_open = balance_payable > 0 && !paid_on;
		if (may_write && (!filed_on || is_open)) {
			const label = filed_on ? __("Mark as Paid") : __("Mark as Filed");
			frm.add_custom_button(label, () => fbr_e_invoicing.enter_filing(frm, label));
			frm.change_custom_button_type(label, null, "primary");
		}
	},

	enter_filing(frm, title) {
		const { filed_on, balance_payable } = frm.doc;
		const today = frappe.datetime.get_today();
		const dialog = new frappe.ui.Dialog({
			title,
			fields: [
				{
					fieldname: "filed_on",
					fieldtype: "Date",
					label: __("Filed On"),
					default: filed_on || today,
					reqd: 1,
				},
				...(balance_payable > 0
					? [
							{
								fieldname: "paid_on",
								fieldtype: "Date",
								label: __("Paid On"),
								default: today,
								description: __("Leave it empty if it is not paid yet."),
							},
							{ fieldname: "cpr_no", fieldtype: "Data", label: __("CPR No") },
					  ]
					: []),
			],
			primary_action_label: __("Save"),
			async primary_action(values) {
				await frm.set_value({ paid_on: "", cpr_no: "", ...values });
				dialog.hide();
				await frm.save("Update");
			},
		});
		dialog.show();
	},
});
