// {% include "fbr_e_invoicing/public/js/fbr_actions.js" %}

frappe.ui.form.on("Payment Entry", {
	refresh(frm) {
		fbr_e_invoicing.offer_advance_receipt_invoice(frm);
		fbr_e_invoicing.offer_withheld_tax(frm);
	},
	party: (frm) => fbr_e_invoicing.offer_withheld_tax(frm),
	payment_type: (frm) => fbr_e_invoicing.offer_withheld_tax(frm),
});

Object.assign(fbr_e_invoicing, {
	is_receipt: (doc) => doc.payment_type === "Receive" && doc.party_type === "Customer",

	// Rule 160 of the Sales Tax Rules: every advance payment gets its own invoice.
	offer_advance_receipt_invoice(frm) {
		const doc = frm.doc;
		if (!doc.__onload?.uses_fbr || doc.docstatus !== 1 || !fbr_e_invoicing.is_receipt(doc)) return;
		const has_order = (doc.references || []).some(
			(row) => row.reference_doctype === "Sales Order" && row.allocated_amount > 0
		);
		if (!has_order && !(doc.unallocated_amount > 0)) return;

		const make = (args) =>
			frappe.model.open_mapped_doc({
				method: "fbr_e_invoicing.api.fbr_advance.make_advance_receipt_invoice",
				frm,
				args,
			});
		frm.add_custom_button(
			__("Advance Receipt Invoice"),
			() => {
				if (has_order) return make({});
				frappe.prompt(
					{
						fieldname: "sales_order",
						fieldtype: "Link",
						options: "Sales Order",
						label: __("Sales Order This Advance Was Paid For"),
						reqd: 1,
						get_query: () => ({
							filters: { customer: doc.party, company: doc.company, docstatus: 1 },
						}),
					},
					make,
					__("Advance Receipt Invoice")
				);
			},
			__("Create")
		);
	},

	offer_withheld_tax(frm) {
		const label = __("Tax Withheld by Customer");
		frm.remove_custom_button(label);
		const { doc } = frm;
		const currency = erpnext.get_currency(doc.company);
		// In another currency nobody knows whether the tax is in rupees.
		const in_rupees = [doc.paid_from_account_currency, doc.paid_to_account_currency].every(
			(name) => !name || name === currency
		);
		if (doc.docstatus !== 0 || !doc.party || !fbr_e_invoicing.is_receipt(doc) || !in_rupees) return;
		if (currency !== "PKR") return;
		frm.add_custom_button(label, () => fbr_e_invoicing.enter_withheld_tax(frm));
	},

	// The customer has paid less than the invoices, and gives the rest to FBR.
	async enter_withheld_tax(frm) {
		const { doc } = frm;
		const accounts = await fbr_e_invoicing.call(
			"fbr_withholding.get_accounts_for_withheld_tax",
			{ company: doc.company },
			" "
		);
		const kinds = [
			{ key: "income_tax", description: __("Income tax withheld by the customer") },
			{ key: "sales_tax", description: __("Sales tax withheld by the customer") },
		];
		const get_row = (account) => (doc.deductions || []).find((row) => row.account === account);
		const entered = Object.fromEntries(
			kinds.map(({ key }) => [key, flt(accounts[key] && get_row(accounts[key])?.amount)])
		);
		const settled = flt(doc.paid_amount) + entered.income_tax + entered.sales_tax;

		// The rate is one of the amount that is settled, so the tax follows both.
		const apply_rate = () => {
			const rate = flt(dialog.get_value("rate"));
			if (rate > 0) {
				const amount = Math.round((flt(dialog.get_value("settled")) * rate) / 100);
				dialog.set_value("income_tax", amount);
			}
		};
		const show_received = () => {
			const values = dialog.get_values(true) || {};
			const received = flt(values.settled) - flt(values.income_tax) - flt(values.sales_tax);
			dialog.set_value("received", flt(received, 2));
		};
		const account_field = (key) => ({
			fieldname: `${key}_account`,
			fieldtype: "Link",
			options: "Account",
			label: __("Account"),
			default: accounts[key],
			mandatory_depends_on: `eval:doc.${key} > 0`,
			get_query: () => ({ filters: { company: doc.company, is_group: 0 } }),
		});
		const amount_field = (fieldname, label, value, extra = {}) => ({
			fieldname,
			fieldtype: "Currency",
			options: "PKR",
			label,
			default: value,
			change: show_received,
			...extra,
		});
		const dialog = new frappe.ui.Dialog({
			title: __("Tax Withheld by Customer"),
			fields: [
				amount_field("settled", __("Amount Settled, With the Tax"), settled, {
					reqd: 1,
					description: __("What the invoices are paid with altogether"),
					change() {
						apply_rate();
						show_received();
					},
				}),
				{ fieldtype: "Section Break", label: __("Income Tax") },
				{
					fieldname: "rate",
					fieldtype: "Percent",
					label: __("Rate"),
					description: __("Calculates the amount. Leave it blank to enter the amount."),
					change: apply_rate,
				},
				{ fieldtype: "Column Break" },
				amount_field("income_tax", __("Amount Withheld"), entered.income_tax),
				account_field("income_tax"),
				{ fieldtype: "Section Break", label: __("Sales Tax") },
				amount_field("sales_tax", __("Amount Withheld"), entered.sales_tax),
				{ fieldtype: "Column Break" },
				account_field("sales_tax"),
				{ fieldtype: "Section Break" },
				amount_field("received", __("Received"), flt(doc.paid_amount), {
					read_only: 1,
					change: null,
				}),
			],
			primary_action_label: __("Apply"),
			async primary_action(values) {
				const received = flt(flt(values.settled) - flt(values.income_tax) - flt(values.sales_tax), 2);
				if (received <= 0) {
					frappe.msgprint(__("More was withheld than settled."));
					return;
				}
				dialog.hide();
				for (const { key, description } of kinds) {
					const account = values[`${key}_account`];
					const amount = flt(values[key]);
					let row = get_row(account) || get_row(accounts[key]);
					if (!amount) {
						if (row) frm.get_field("deductions").grid.grid_rows_by_docname[row.name]?.remove();
						continue;
					}
					row = row || frm.add_child("deductions");
					Object.assign(row, {
						account,
						amount,
						description: row.description || description,
						cost_center: row.cost_center || doc.cost_center || accounts.cost_center,
					});
				}
				// ERPNext may have calculated the amount from the invoices. It must not do so again.
				frm.amount_from_references = null;
				// Not with set_value: ERPNext would divide the lower amount among the invoices again.
				Object.assign(doc, {
					paid_amount: received,
					base_paid_amount: received,
					received_amount: received,
					base_received_amount: received,
				});
				frm.dirty();
				frm.refresh_fields();
				frm.events.set_total_allocated_amount(frm);
			},
		});
		dialog.show();
	},
});
