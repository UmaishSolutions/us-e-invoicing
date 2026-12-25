// The library of provisions: what the law says about goods, and which sale type follows from it.
// {% include "fbr_e_invoicing/public/js/fbr_actions.js" %}

Object.assign(fbr_e_invoicing, {
	// How a provision was found, see `fbr_provisions.find_provisions`.
	match_badge(found) {
		const [label, color] = {
			law: [__("Names the HS Code"), "green"],
			usual: [__("Usual for the HS Code"), "blue"],
			words: [__("Similar Words"), "gray"],
			otherwise: [__("If Nothing Else Fits"), "gray"],
		}[found];
		return fbr_e_invoicing.badge(label, color);
	},

	// What a provision is about, and its small print. `more`: badges and the like that belong to it.
	describe_provision(row, ...more) {
		const { escape, badge } = fbr_e_invoicing;
		const notes = [
			row.about !== "Rate" && badge(__(row.about)),
			row.applies_to !== "Supplies and Imports" && badge(__("Only {0}", [__(row.applies_to)])),
			...more,
		];
		return [
			escape(row.description),
			row.conditions && `<div class="fbr-note">${escape(row.conditions)}</div>`,
			notes.some(Boolean) && `<div class="fbr-badges">${notes.filter(Boolean).join("")}</div>`,
		]
			.filter(Boolean)
			.join("");
	},

	// `may_use(row)`: whether a row gets the button Use. It has the name of its provision as `data-use`.
	provision_table(rows, may_use = () => false) {
		const { escape, link, match_badge, describe_provision } = fbr_e_invoicing;
		const use = (row) =>
			$("<div></div>")
				.append(fbr_e_invoicing.button({ label: __("Use") }).attr("data-use", row.name))
				.html();
		return fbr_e_invoicing.table(
			rows.map((row) => [
				link("FBR Provision", row.name),
				describe_provision(row, match_badge(row.found)),
				`${escape(row.rate)}<div class="fbr-note">${escape(row.sale_type)}</div>`,
				may_use(row) ? use(row) : "",
			]),
			{ headings: [__("Provision"), __("Goods, Services or Case"), __("Rate and Sale Type"), ""] }
		);
	},

	// What a provision means for the fields of an item. Those that it does not need are empty.
	get_item_values({ sale_type, fbr_rate, sro_schedule_no, serial_no }) {
		return {
			custom_sale_type: sale_type,
			custom_fbr_rate: fbr_rate || "",
			custom_fbr_sro_schedule_no: sro_schedule_no || "",
			custom_fbr_sro_item_serial_no: (sro_schedule_no && serial_no) || "",
		};
	},

	// Look for the sale type of an item in the law. `apply(values)` gets the values for its fields.
	find_sale_type({ hs_code, text, apply }) {
		let rows = [];
		const has_sale_type = (row) => row.about === "Rate" && row.sale_type;
		const is_excise_duty = (row) => row.about === "Federal Excise Duty" && row.sro_schedule_no;

		const search = async (args) => {
			rows = await fbr_e_invoicing.call("fbr_provisions.find_provisions", args, " ");
			const nothing = rows.every((row) => row.found === "otherwise");
			dialog.fields_dict.results.$wrapper.html(
				fbr_e_invoicing.stack(
					nothing
						? __("No schedule and no SRO names these goods. Then the standard rate applies.")
						: __(
								"More than one can fit. Read the conditions, and choose the one that describes the goods."
						  ),
					fbr_e_invoicing.provision_table(rows, (row) => has_sale_type(row) || is_excise_duty(row))
				)
			);
		};

		const use = (row) => {
			if (is_excise_duty(row)) {
				apply({
					custom_fbr_fed_sro_schedule_no: row.sro_schedule_no,
					custom_fbr_fed_sro_item_serial_no: row.serial_no || "",
				});
				frappe.show_alert(__("Make sure the taxes include Federal Excise Duty: {0}.", [row.rate]));
				return;
			}
			const code = dialog.get_value("hs_code");
			apply({
				...(code ? { custom_hs_code: code } : {}),
				...fbr_e_invoicing.get_item_values(row),
			});
			dialog.hide();
			frappe.show_alert(__("Make sure the Item Tax Template charges {0}.", [row.rate]));
		};

		const dialog = new frappe.ui.Dialog({
			title: __("Find Sale Type"),
			size: "extra-large",
			fields: [
				{
					fieldname: "hs_code",
					fieldtype: "Link",
					options: "HS Code",
					label: __("HS Code"),
					default: hs_code,
				},
				{ fieldtype: "Column Break" },
				{
					fieldname: "text",
					fieldtype: "Data",
					label: __("Words That Describe the Goods or Service"),
					default: text,
				},
				{ fieldtype: "Section Break" },
				{ fieldname: "results", fieldtype: "HTML" },
			],
			primary_action_label: __("Search"),
			primary_action: () =>
				search({ hs_code: dialog.get_value("hs_code"), text: dialog.get_value("text") }),
		});
		dialog.fields_dict.results.$wrapper.on("click", "[data-use]", ({ currentTarget }) =>
			use(rows.find((row) => row.name === currentTarget.dataset.use))
		);
		dialog.show();
		// The fields of the dialog do not have their values yet.
		search({ hs_code, text });
	},

	// Below the fields of a form: what its sale type is for, and what the chosen SRO says. `fields`: their
	// names {sale_type, schedule, serial}.
	async show_sale_type_help(frm, fields) {
		const get_args = () => ({
			sale_type: frm.doc[fields.sale_type] || "",
			schedule_no: frm.doc[fields.schedule] || "",
			serial_no: frm.doc[fields.serial] || "",
		});
		const args = get_args();
		const help =
			args.sale_type || args.schedule_no
				? await fbr_e_invoicing.call("fbr_provisions.describe_sale_type", args)
				: {};
		// Another item may be open by now, or another type chosen.
		if (JSON.stringify(args) !== JSON.stringify(get_args())) return;
		const { sale_type, provision } = help;
		frm.set_df_property(
			fields.sale_type,
			"description",
			sale_type?.description ? fbr_e_invoicing.describe_sale_type(sale_type) : ""
		);
		frm.set_df_property(
			fields.serial,
			"description",
			provision ? fbr_e_invoicing.describe_chosen_provision(provision) : ""
		);
	},

	describe_sale_type({ description, buyer, rate, what_to_fill_in, law, input_tax }) {
		const { escape } = fbr_e_invoicing;
		const facts = [
			[__("Buyer"), buyer],
			[__("Rate"), rate],
			[__("What to Fill In"), what_to_fill_in],
			[__("Law"), law],
			[__("Input Tax"), input_tax],
		]
			.filter(([, value]) => value)
			.map(([label, value]) => `<dt>${label}</dt><dd>${escape(value)}</dd>`);
		return `${escape(description)}<details class="fbr-more">
			<summary>${__("What to fill in, and the law")}</summary>
			<dl class="fbr-facts">${facts.join("")}</dl>
		</details>`;
	},

	describe_chosen_provision(row) {
		const { escape, link, badge } = fbr_e_invoicing;
		const ended = !row.in_force && badge(__("Does Not Apply Now"), "orange");
		const text = [row.description, row.rate, row.conditions].filter(Boolean).map(escape).join(" · ");
		return [link("FBR Provision", row.name), text, ended].filter(Boolean).join(" ");
	},
});
