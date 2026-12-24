// Looking up the rate, SRO and serial number in FBR's own lists, for an Item or a row of an invoice.
// {% include "fbr_e_invoicing/public/js/fbr_actions.js" %}

Object.assign(fbr_e_invoicing, {
	// `targets`: [{label, sale_type}] of what they can be for. `apply(index, values)` gets the values of
	// the fields, which have the same names on the Item and in the rows.
	choose_rate({ company, targets, apply }) {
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
		const get_index = () => (targets.length > 1 ? cint(dialog.get_value("target")) : 0);
		const load_rates = () => {
			const values = {
				company: dialog.get_value("company"),
				sale_type: targets[get_index()].sale_type,
			};
			if (values.company && values.sale_type) load("rate", "get_rates", values);
		};

		const dialog = new frappe.ui.Dialog({
			title: __("FBR Rate and SRO"),
			fields: [
				{
					fieldname: "company",
					fieldtype: "Link",
					options: "Company",
					label: __("Company"),
					default: company,
					reqd: 1,
					change: load_rates,
				},
				{
					fieldname: "target",
					fieldtype: "Select",
					label: __("Row"),
					options: targets.map(({ label }, index) => ({ label, value: String(index) })),
					default: "0",
					hidden: targets.length < 2,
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
				apply(get_index(), {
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
});
