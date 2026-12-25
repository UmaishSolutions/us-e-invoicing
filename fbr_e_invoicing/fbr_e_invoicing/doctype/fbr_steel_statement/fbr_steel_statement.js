// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

// {% include "fbr_e_invoicing/public/js/fbr_monthly.js" %}

frappe.ui.form.on("FBR Steel Statement", {
	...fbr_e_invoicing.MONTHLY_FORM,

	refresh(frm) {
		fbr_e_invoicing.show_statement(frm, {
			first: __("Save it, and the supplies are filled in from your invoices of this month."),
			outdated: __("Sales of steel were added or cancelled in this month after it was filled in."),
			annexes: [["Annex-K", "Annex-K"]],
			table: "supplies",
		});
		fbr_e_invoicing.show_annex_k(frm);
	},
});

Object.assign(fbr_e_invoicing, {
	show_annex_k(frm) {
		const { escape, stack, table } = fbr_e_invoicing;
		const show = (amount, is_money) => {
			if (!amount) return "–";
			if (is_money) return format_number(amount, null, 2);
			return frappe.format(amount, { fieldtype: "Float" }, { only_value: true });
		};
		const heading = (name) => `<span class="fbr-wrap">${escape(__(name))}</span>`;
		const parts = frm.is_new() ? [] : frm.doc.__onload?.parts || [];
		const tables = parts.map(({ names, rows }) =>
			table(
				rows.map(({ reference, description, is_money, amounts }) => [
					escape(reference),
					escape(description),
					...amounts.map((amount) => show(amount, is_money)),
				]),
				{
					headings: [__("Row"), __("Description"), ...names.map(heading)],
					numbers: names.map((_name, index) => index + 2),
				}
			)
		);
		frm.get_field("lines_html").$wrapper.html(tables.length ? stack(...tables) : "");
	},
});

frappe.ui.form.on("FBR Steel Statement Ship", {
	ships_add(frm, cdt, cdn) {
		frappe.model.set_value(cdt, cdn, "first_month", frm.doc.from_date);
	},
});
