// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

// {% include "fbr_e_invoicing/public/js/fbr_actions.js" %}

frappe.ui.form.on("FBR Goods Declaration", {
	setup(frm) {
		frm.set_query("company", () => ({ filters: { custom_fbr_enabled: 1 } }));
		frm.set_query("invoice", "invoices", () => ({
			filters: { company: frm.doc.company, docstatus: 1, is_return: 0 },
		}));
		const queries = {
			paid_from: { root_type: ["in", ["Asset", "Liability"]] },
			sales_tax_account: { root_type: ["in", ["Asset", "Liability"]] },
			additional_sales_tax_account: { root_type: ["in", ["Asset", "Liability"]] },
			income_tax_account: { root_type: ["in", ["Asset", "Liability"]] },
			duty_account: {},
		};
		for (const [fieldname, filters] of Object.entries(queries)) {
			frm.set_query(fieldname, () => ({
				filters: { company: frm.doc.company, is_group: 0, ...filters },
			}));
		}
	},

	refresh(frm) {
		const { docstatus, direction, total_paid } = frm.doc;
		fbr_e_invoicing.show_columns_of_declaration(frm);
		if (docstatus === 0) {
			frm.add_custom_button(__("Get Goods from the Invoices"), () => fbr_e_invoicing.get_goods(frm));
			frm.set_intro(
				direction === "Import"
					? __(
							"Enter what the papers of the customs say. The sales tax return takes the tax on your imports from here."
					  )
					: __("Enter what was declared to the customs. Annex-D of the sales tax return lists it.")
			);
		}
		if (docstatus !== 1 || direction !== "Import") return;
		const { journal_entry, has_receipts } = frm.doc.__onload || {};
		const create = (label, method) =>
			frm.add_custom_button(
				label,
				() =>
					frappe.model.open_mapped_doc({
						method: `fbr_e_invoicing.api.fbr_customs.${method}`,
						frm,
					}),
				__("Create")
			);
		if (journal_entry) {
			frm.add_custom_button(
				__("Journal Entry"),
				() => frappe.set_route("Form", "Journal Entry", journal_entry),
				__("Show")
			);
		} else if (total_paid && frappe.model.can_create("Journal Entry")) {
			create(__("Journal Entry"), "make_journal_entry");
			frm.page.set_inner_btn_group_as_primary(__("Create"));
			frm.set_intro(__("What was paid at the customs is not booked yet."), "orange");
		}
		if (has_receipts && frappe.model.can_create("Landed Cost Voucher")) {
			create(__("Landed Cost Voucher"), "make_landed_cost_voucher");
		}
	},

	direction: (frm) => {
		frm.clear_table("invoices");
		frm.refresh_field("invoices");
		fbr_e_invoicing.show_columns_of_declaration(frm);
	},
	cash_date(frm) {
		if (!frm.doc.posting_date) frm.set_value("posting_date", frm.doc.cash_date);
	},
	other_charges: (frm) => fbr_e_invoicing.add_up_declaration(frm),
	items_remove: (frm) => fbr_e_invoicing.add_up_declaration(frm),
});

frappe.ui.form.on("FBR Goods Declaration Invoice", {
	invoices_add(frm, cdt, cdn) {
		const invoice_type = frm.doc.direction === "Export" ? "Sales Invoice" : "Purchase Invoice";
		frappe.model.set_value(cdt, cdn, "invoice_type", invoice_type);
	},
});

const calculate_row = (frm, cdt, cdn) => {
	const row = frappe.get_doc(cdt, cdn);
	const taxable_value = flt(row.value) + flt(row.customs_duties) + flt(row.fed);
	frappe.model.set_value(cdt, cdn, "taxable_value", taxable_value);
	if (flt(row.sales_tax_rate)) {
		const sales_tax = flt((taxable_value * row.sales_tax_rate) / 100, 2);
		frappe.model.set_value(cdt, cdn, "sales_tax", sales_tax);
	}
	fbr_e_invoicing.add_up_declaration(frm);
};
const add_up = (frm) => fbr_e_invoicing.add_up_declaration(frm);

frappe.ui.form.on("FBR Goods Declaration Item", {
	item_code(frm, cdt, cdn) {
		const row = frappe.get_doc(cdt, cdn);
		if (!row.item_code) return;
		frappe.db.get_value("Item", row.item_code, "item_name").then(({ message }) => {
			frappe.model.set_value(cdt, cdn, "description", message?.item_name || row.item_code);
		});
	},
	value: calculate_row,
	customs_duties: calculate_row,
	fed: calculate_row,
	sales_tax_rate: calculate_row,
	sales_tax: add_up,
	additional_sales_tax: add_up,
	income_tax: add_up,
	short_shipped: add_up,
});

Object.assign(fbr_e_invoicing, {
	show_columns_of_declaration(frm) {
		const is_import = frm.doc.direction !== "Export";
		const { grid } = frm.get_field("items");
		for (const fieldname of ["customs_duties", "sales_tax", "additional_sales_tax", "income_tax"]) {
			grid.update_docfield_property(fieldname, "hidden", is_import ? 0 : 1);
		}
		grid.update_docfield_property("short_shipped", "hidden", is_import ? 1 : 0);
		// The grid keeps the columns that it has drawn first.
		grid.reset_grid();
	},

	add_up_declaration(frm) {
		const total = (fieldname) => (frm.doc.items || []).reduce((sum, row) => sum + flt(row[fieldname]), 0);
		const paid = {
			total_duties: total("customs_duties"),
			total_fed: total("fed"),
			total_sales_tax: total("sales_tax"),
			total_additional_sales_tax: total("additional_sales_tax"),
			total_income_tax: total("income_tax"),
		};
		const sum_paid = Object.values(paid).reduce(
			(sum, amount) => sum + amount,
			flt(frm.doc.other_charges)
		);
		frm.set_value({
			...paid,
			total_value: total("value"),
			total_short_shipped: total("short_shipped"),
			// What was paid at the customs on exports is no input tax.
			total_paid: frm.doc.direction === "Export" ? 0 : sum_paid,
		});
	},

	async get_goods(frm) {
		const invoices = (frm.doc.invoices || []).map((row) => row.invoice).filter(Boolean);
		if (!invoices.length) {
			frappe.msgprint(__("Enter the invoices first."));
			return;
		}
		const { direction } = frm.doc;
		const rows = await fbr_e_invoicing.call("fbr_customs.get_goods", { direction, invoices });
		if (!rows.length) {
			frappe.msgprint(__("There are no goods on these invoices."));
			return;
		}
		const replace = () => {
			frm.clear_table("items");
			for (const row of rows) frm.add_child("items", row);
			frm.refresh_field("items");
			for (const row of frm.doc.items) calculate_row(frm, row.doctype, row.name);
			frm.dirty();
		};
		const has_goods = (frm.doc.items || []).some((row) => row.description || row.value);
		if (has_goods) frappe.confirm(__("Replace the goods that are entered already?"), replace);
		else replace();
	},
});
