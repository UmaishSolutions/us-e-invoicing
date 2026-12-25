// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

// {% include "fbr_e_invoicing/public/js/fbr_actions.js" %}

frappe.ui.form.on("FBR Stock Transfer Note", {
	setup(frm) {
		frm.set_query("company", () => ({ filters: { custom_fbr_enabled: 1 } }));
		frm.set_query("stock_entry", () => ({
			filters: {
				docstatus: ["<", 2],
				purpose: ["in", ["Material Transfer", "Material Transfer for Manufacture"]],
				...(frm.doc.company && { company: frm.doc.company }),
			},
		}));
		for (const fieldname of ["from_warehouse", "to_warehouse"]) {
			frm.set_query(fieldname, () => ({
				filters: { company: frm.doc.company, is_group: 0, warehouse_type: ["!=", "Transit"] },
			}));
		}
	},

	async onload(frm) {
		if (!frm.is_new() || frm.doc.authorised_by) return;
		const signatory = await fbr_e_invoicing.call("fbr_stock_transfer.get_signatory");
		if (frm.is_new() && !frm.doc.authorised_by) frm.set_value(signatory);
	},

	refresh(frm) {
		const { docstatus, status } = frm.doc;
		if (docstatus === 0) {
			frm.set_intro(
				__(
					"It has to be with the goods on the road, or the digital invoice. Submit it before they leave, and print a copy for each end."
				)
			);
		}
		if (docstatus !== 1) return;
		const print = () => frappe.utils.print(frm.doctype, frm.docname, frm.doctype, "", frappe.boot.lang);
		frm.add_custom_button(__("Print Note"), print);
		if (status !== "In Transit" || !frm.perm[0]?.write) return;
		frm.set_intro(__("The warehouse has not acknowledged yet what has arrived."), "orange");
		const label = __("Acknowledge Receipt");
		frm.add_custom_button(label, () => fbr_e_invoicing.acknowledge_receipt(frm, label));
		frm.change_custom_button_type(label, null, "primary");
	},

	async stock_entry(frm) {
		const { stock_entry } = frm.doc;
		if (!stock_entry) return;
		const dispatch = await fbr_e_invoicing.call("fbr_stock_transfer.get_dispatch", { stock_entry });
		if (frm.doc.stock_entry !== stock_entry) return;
		const { items, ...values } = dispatch;
		// Setting a warehouse asks for its address, and the Stock Entry may have another one.
		Object.assign(frm.doc, values);
		frm.clear_table("items");
		for (const row of items) frm.add_child("items", row);
		frm.refresh_fields();
	},

	from_warehouse: (frm) => fbr_e_invoicing.set_premises(frm, "from_warehouse", "from_address"),
	to_warehouse: (frm) => fbr_e_invoicing.set_premises(frm, "to_warehouse", "to_address"),
});

frappe.ui.form.on("FBR Stock Transfer Note Item", {
	item_code(frm, cdt, cdn) {
		const row = frappe.get_doc(cdt, cdn);
		if (!row.item_code) return;
		frappe.db.get_value("Item", row.item_code, "item_name").then(({ message }) => {
			frappe.model.set_value(cdt, cdn, "description", message?.item_name || row.item_code);
		});
	},
});

Object.assign(fbr_e_invoicing, {
	async set_premises(frm, fieldname, address_field) {
		const warehouse = frm.doc[fieldname];
		const address = warehouse
			? await fbr_e_invoicing.call("fbr_stock_transfer.get_warehouse_address", { warehouse })
			: "";
		if (frm.doc[fieldname] === warehouse) frm.set_value(address_field, address);
	},

	acknowledge_receipt(frm, title) {
		const read_only = { read_only: 1, in_list_view: 1 };
		const dialog = new frappe.ui.Dialog({
			title,
			size: "large",
			fields: [
				{
					fieldname: "received_on",
					fieldtype: "Datetime",
					label: __("Received On"),
					default: frappe.datetime.now_datetime(),
					reqd: 1,
				},
				{ fieldtype: "Column Break" },
				{
					fieldname: "received_by",
					fieldtype: "Data",
					label: __("Acknowledged By"),
					default: frappe.session.user_fullname,
					reqd: 1,
				},
				{ fieldname: "received_designation", fieldtype: "Data", label: __("Designation") },
				{ fieldtype: "Section Break" },
				{
					fieldname: "goods",
					fieldtype: "Table",
					label: __("Goods"),
					description: __("Change the quantity of what has not arrived in full."),
					cannot_add_rows: true,
					cannot_delete_rows: true,
					in_place_edit: true,
					data: frm.doc.items.map((row) => ({ ...row, received_qty: row.qty })),
					fields: [
						{
							fieldname: "description",
							fieldtype: "Data",
							label: __("Goods"),
							columns: 4,
							...read_only,
						},
						{
							fieldname: "qty",
							fieldtype: "Float",
							label: __("Dispatched"),
							columns: 2,
							...read_only,
						},
						{ fieldname: "uom", fieldtype: "Data", label: __("UOM"), columns: 2, ...read_only },
						{
							fieldname: "received_qty",
							fieldtype: "Float",
							label: __("Received"),
							columns: 2,
							in_list_view: 1,
						},
					],
				},
				{ fieldname: "receipt_remarks", fieldtype: "Small Text", label: __("Remarks") },
			],
			primary_action_label: __("Save"),
			async primary_action({ goods, ...values }) {
				frm.doc.items.forEach((row, index) => {
					frappe.model.set_value(row.doctype, row.name, "received_qty", goods[index].received_qty);
				});
				await frm.set_value(values);
				dialog.hide();
				await frm.save("Update");
			},
		});
		dialog.show();
	},
});
