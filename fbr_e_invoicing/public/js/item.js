// {% include "fbr_e_invoicing/public/js/fbr_actions.js" %}

Object.assign(fbr_e_invoicing, {
	// Look up the rate, SRO and serial number in FBR's own lists.
	choose_rate(frm) {
		const options = { rate: [], schedule: [], serial: [] };

		const show = (fieldname, rows) => {
			options[fieldname] = rows;
			dialog.set_df_property(fieldname, "options", ["", ...rows.map((row) => row.label)]);
			dialog.set_value(fieldname, "");
		};
		const load = async (fieldname, method, args) => {
			// An SRO belongs to one rate, and a serial number to one SRO.
			const order = Object.keys(options);
			order.slice(order.indexOf(fieldname)).forEach((name) => show(name, []));
			show(fieldname, (await fbr_e_invoicing.call(`fbr_reference.${method}`, args, " ")) || []);
			if (fieldname === "rate" && !options.rate.length) {
				frappe.show_alert({
					message: __("FBR has no rate for this Sale Type, or does not answer right now."),
					indicator: "orange",
				});
			}
		};
		const chosen = (fieldname) =>
			options[fieldname].find((row) => row.label === dialog.get_value(fieldname));
		const load_rates = () => {
			const company = dialog.get_value("company");
			if (company) load("rate", "get_rates", { company, sale_type: frm.doc.custom_sale_type });
		};

		const dialog = new frappe.ui.Dialog({
			title: __("FBR Rate and SRO"),
			fields: [
				{
					fieldname: "company",
					fieldtype: "Link",
					options: "Company",
					label: __("Company"),
					default: frappe.defaults.get_user_default("Company"),
					reqd: 1,
					change: load_rates,
				},
				{
					fieldname: "rate",
					fieldtype: "Select",
					label: __("Rate"),
					reqd: 1,
					change() {
						const rate = chosen("rate");
						if (!rate) return;
						load("schedule", "get_sro_schedules", {
							company: dialog.get_value("company"),
							rate_id: rate.id,
						});
					},
				},
				{
					fieldname: "schedule",
					fieldtype: "Select",
					label: __("SRO / Schedule No"),
					change() {
						const schedule = chosen("schedule");
						if (!schedule) return;
						load("serial", "get_sro_items", {
							company: dialog.get_value("company"),
							sro_id: schedule.id,
						});
					},
				},
				{ fieldname: "serial", fieldtype: "Select", label: __("SRO Item Serial No") },
			],
			primary_action_label: __("Use These"),
			primary_action(values) {
				// Plain percentages come from the Item Tax Template.
				const plain = /^\d+(\.\d+)?\s*%$|^exempt$/i.test(values.rate);
				frm.set_value({
					custom_fbr_rate: plain ? "" : values.rate,
					custom_fbr_sro_schedule_no: values.schedule || "",
					custom_fbr_sro_item_serial_no: values.serial || "",
				});
				dialog.hide();
				if (plain) {
					frappe.show_alert(__("Make sure the Item Tax Template charges {0}.", [values.rate]));
				}
			},
		});
		dialog.show();
		load_rates();
	},

	// An HS Code or Sale Type that FBR did not accept is corrected on the item once, and from
	// there on all invoices that were rejected because of it.
	async correct_rejected(frm) {
		if (!(await fbr_e_invoicing.save_first(frm))) return;
		const { name: item_code, custom_hs_code, custom_sale_type } = frm.doc;
		const { invoices, total } = await fbr_e_invoicing.call(
			"fbr_rejection.get_rejected_invoices",
			{ item_code },
			" "
		);
		if (!total) {
			frappe.msgprint({
				title: __("Correct Rejected Invoices"),
				message: __("No rejected invoice has another HS Code or Sale Type for this item."),
			});
			return;
		}
		const rows = invoices.map(
			(row) => `<tr>
				<td>${fbr_e_invoicing.link(row.doctype, row.name)}
					<div class="text-muted small">${frappe.datetime.str_to_user(row.posting_date)}</div></td>
				<td>${fbr_e_invoicing.escape(row.customer_name)}</td>
				<td>${fbr_e_invoicing.as_html(row.message)}</td>
			</tr>`
		);
		const more =
			total > invoices.length
				? `<p>${__("These are the {0} oldest of {1}. Do the same again for the others.", [
						invoices.length,
						total,
				  ])}</p>`
				: "";
		const dialog = new frappe.ui.Dialog({
			title: __("Correct Rejected Invoices"),
			size: "large",
			fields: [
				{
					fieldtype: "HTML",
					options: `<p>${__(
						"FBR rejected these invoices. In the rows of this item they get the HS Code {0} and the Sale Type {1}. Then they are sent again.",
						[fbr_e_invoicing.bold(custom_hs_code), fbr_e_invoicing.bold(custom_sale_type)]
					)}</p>${more}
					<table class="table table-bordered"><tbody>${rows.join("")}</tbody></table>`,
				},
			],
			primary_action_label: __("Correct and Send Again"),
			async primary_action() {
				dialog.hide();
				const result = await fbr_e_invoicing.call(
					"fbr_rejection.correct_rejected_invoices",
					{ item_code },
					__("Correcting the invoices...")
				);
				fbr_e_invoicing.show_queued(result);
			},
		});
		dialog.show();
	},
});

frappe.ui.form.on("Item", {
	refresh(frm) {
		const { custom_hs_code, custom_sale_type } = frm.doc;
		if (frm.is_new() || !custom_sale_type) return;
		frm.add_custom_button(__("Rate and SRO"), () => fbr_e_invoicing.choose_rate(frm), __("FBR"));
		if (custom_hs_code && ["Sales Invoice", "POS Invoice"].some(frappe.model.can_submit)) {
			frm.add_custom_button(
				__("Correct Rejected Invoices"),
				() => fbr_e_invoicing.correct_rejected(frm),
				__("FBR")
			);
		}
	},
});
