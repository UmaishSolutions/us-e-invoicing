// Look up the rate, SRO and serial number in FBR's own lists.
frappe.ui.form.on("Item", {
	refresh(frm) {
		if (frm.is_new() || !frm.doc.custom_sale_type) return;
		frm.add_custom_button(__("Rate and SRO"), () => fbr_choose_rate(frm), __("FBR"));
	},
});

function fbr_choose_rate(frm) {
	const method = (name) => `fbr_e_invoicing.api.fbr_reference.${name}`;
	const options = { rate: [], schedule: [], serial: [] };

	const load = async (fieldname, name, args) => {
		const r = await frappe.call({ method: method(name), args, freeze: true });
		options[fieldname] = r.message || [];
		dialog.set_df_property(
			fieldname,
			"options",
			[""].concat(options[fieldname].map((row) => row.label))
		);
		dialog.set_value(fieldname, "");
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
}
