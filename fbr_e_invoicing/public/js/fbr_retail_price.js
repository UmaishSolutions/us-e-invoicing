// The sales tax on the retail price of 3rd Schedule goods, before a document is saved.
// The same rules as in api/fbr_retail_price.py.

frappe.provide("fbr_e_invoicing");

(() => {
	const FIELD = "custom_fbr_retail_price";
	const ON_NET_TOTAL = "On Net Total";
	const ON_RETAIL_PRICE = "On Retail Price";
	const call = (method, args) => frappe.xcall(`fbr_e_invoicing.api.fbr_retail_price.${method}`, args);

	// {Company: its accounts for sales tax}. A Company that does not use FBR has none.
	const accounts = {};

	fbr_e_invoicing.tax_retail_price = (doctype) => {
		// ERPNext can do this from version 16.33 on.
		if (erpnext.taxable_base_resolvers) {
			erpnext.taxable_base_resolvers[ON_RETAIL_PRICE] = get_taxable_base;
		}

		frappe.ui.form.on(doctype, {
			setup(frm) {
				if (is_offered()) extend_calculation(frm);
			},
			refresh(frm) {
				if ((frm.doc.items || []).some((row) => flt(row[FIELD]))) load_accounts(frm.doc.company);
			},
		});

		frappe.ui.form.on(`${doctype} Item`, {
			item_code: set_price,
			custom_sale_type: set_price,
			custom_fbr_retail_price(frm) {
				frm.cscript.calculate_taxes_and_totals();
			},
		});
	};

	function is_offered() {
		const type = frappe.meta.get_docfield("Sales Taxes and Charges", "charge_type");
		return Boolean(erpnext.taxable_base_resolvers && type?.options.includes(ON_RETAIL_PRICE));
	}

	async function load_accounts(company) {
		if (company && !accounts[company]) {
			accounts[company] = await call("get_sales_tax_accounts", { company });
		}
		return accounts[company] || [];
	}

	async function set_price(frm, cdt, cdn) {
		const row = frappe.get_doc(cdt, cdn);
		const { item_code, custom_sale_type: sale_type } = row;
		const uses_fbr = (await load_accounts(frm.doc.company)).length;
		const price = item_code && uses_fbr ? await call("get_retail_price", { item_code, sale_type }) : 0;
		// Something else may have been chosen since then.
		if (row.item_code !== item_code || row.custom_sale_type !== sale_type) return;
		if (flt(row[FIELD]) !== flt(price)) await frappe.model.set_value(cdt, cdn, FIELD, price);
	}

	function extend_calculation(frm) {
		const { calculate_taxes_and_totals, get_total_for_discount_amount } = frm.cscript;

		frm.cscript.calculate_taxes_and_totals = function (...args) {
			use_retail_price(frm.doc);
			return calculate_taxes_and_totals.apply(this, args);
		};

		// A discount on the grand total must not count on the tax on retail prices getting less.
		frm.cscript.get_total_for_discount_amount = function () {
			const total = get_total_for_discount_amount.call(this);
			if (frm.doc.apply_discount_on === "Net Total") return total;
			const rate = flt(frm.doc.conversion_rate) || 1;
			return (frm._items || frm.doc.items)
				.filter((item) => flt(item[FIELD]))
				.reduce(
					(left, item) => left - add_taxes(this, item, 0, get_retail_value(item) / rate),
					total
				);
		};
	}

	function use_retail_price(doc) {
		const taxes = doc.taxes || [];
		// A return gives back what was charged on its original.
		if (doc.is_return && doc.return_against) return;
		if (!(doc.items || []).some((row) => flt(row[FIELD]))) return;
		if (taxes.some((tax) => cint(tax.included_in_print_rate) && tax.charge_type === "On Item Quantity"))
			return;
		for (const tax of taxes) {
			if (tax.charge_type === ON_NET_TOTAL && accounts[doc.company]?.includes(tax.account_head)) {
				tax.charge_type = ON_RETAIL_PRICE;
			}
		}
	}

	function get_retail_value(row) {
		let quantity = flt(row.qty);
		if (row.custom_fbr_advance_item) {
			quantity = Math.abs(flt(row.custom_fbr_advance_qty)) * (quantity < 0 ? -1 : 1);
		}
		return flt(row[FIELD]) * quantity * (flt(row.conversion_factor) || 1);
	}

	// ERPNext asks for every item, and twice if prices include the tax: to find the net amount, and to
	// calculate the tax on it.
	function get_taxable_base(calc, item, tax) {
		if (flt(item[FIELD])) return get_retail_value(item) / (flt(calc.frm.doc.conversion_rate) || 1);
		if (!cint(tax.included_in_print_rate)) return item.net_amount;
		if (item._unrounded_net_amount != null) return item._unrounded_net_amount;

		// A discount carried over from an order or delivery note comes after the net amount was found.
		const is_discounted =
			calc.discount_amount_applied ||
			(flt(item.mapped_additional_discount_amount) && flt(item.net_amount) !== flt(item.amount));
		if (is_discounted || !flt(item.qty)) return item.net_amount;
		return flt(item.amount) / add_taxes(calc, item, 1, 0, true);
	}

	// `net` with the taxes on it and on `retail_value`: all of them, or those that prices include.
	function add_taxes(calc, item, net, retail_value, inside_price = false) {
		const rates = calc._load_item_tax_rate(item.item_tax_rate);
		const amounts = {};
		const totals = {};
		let total = net;
		for (const tax of calc.frm.doc.taxes || []) {
			const base = {
				[ON_NET_TOTAL]: net,
				[ON_RETAIL_PRICE]: retail_value || net,
				"On Previous Row Amount": amounts[tax.row_id],
				"On Previous Row Total": totals[tax.row_id],
			}[tax.charge_type];
			const counts = !inside_price || cint(tax.included_in_print_rate);
			amounts[tax.idx] = counts ? (flt(base) * flt(calc._get_tax_rate(tax, rates))) / 100 : 0;
			total += amounts[tax.idx];
			totals[tax.idx] = total;
		}
		return total;
	}
})();
