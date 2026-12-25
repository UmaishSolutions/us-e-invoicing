// {% include "fbr_e_invoicing/public/js/fbr_actions.js" %}

Object.assign(fbr_e_invoicing, {
	// The top of the FBR tab: what this Company does with FBR, and what is missing for it.
	async show_company_panel(frm) {
		const $panel = frm.fields_dict.custom_fbr_stats_html?.$wrapper;
		if (!$panel) return;
		const company = frm.doc.name;
		if (frm.is_new()) {
			$panel.html(`<p class="fbr-note">${__("Save the Company first.")}</p>`);
			return;
		}
		const status = await fbr_e_invoicing.call("fbr_dashboard.get_company_status", { company });
		if (frm.doc.name !== company) return;

		const [label, color, text] = fbr_e_invoicing.describe_company(status);
		const buttons = [
			status.may_open_dashboard && {
				label: __("Open FBR Dashboard"),
				route: ["fbr-dashboard", { company }],
			},
			status.steps.length && {
				label: __("Test Connection"),
				onclick: () => fbr_e_invoicing.test_connection(frm),
			},
		].filter(Boolean);
		const $content = $(
			fbr_e_invoicing.stack(
				fbr_e_invoicing.badge(label, color),
				fbr_e_invoicing.escape(text),
				...fbr_e_invoicing.get_warnings(status.notices.map((notice) => notice.text)),
				status.enabled && buttons.length && `<div class="fbr-buttons"></div>`,
				`<div class="fbr-steps fbr-stack fbr-wide"></div>`
			)
		).addClass("fbr-panel");
		$content.find(".fbr-buttons").append(buttons.map((button) => fbr_e_invoicing.button(button)));
		$panel.empty().append($content);
		fbr_e_invoicing.show_steps($panel.find(".fbr-steps"), status.steps, status.production);
	},

	describe_company({ enabled, production, mode, since, counts, sees_all_invoices }) {
		if (!enabled) {
			return [__("Off"), "gray", __("The invoices of this Company are not sent to FBR.")];
		}
		if (!mode) {
			return [__("Mode Missing"), "red", __("Choose a Mode. Nothing is sent to FBR before that.")];
		}
		const { waiting, ...open } = counts;
		const urgent = Object.values(open).reduce((total, count) => total + count, 0);
		const news = [];
		if (urgent) news.push(__("Invoices that need attention: {0}.", [urgent]));
		else if (sees_all_invoices) news.push(__("No invoice needs attention."));
		if (waiting) news.push(__("Waiting to be sent: {0}.", [waiting]));
		return production
			? [
					__("Reporting to FBR"),
					"green",
					[__("Since {0}.", [frappe.datetime.str_to_user(since)]), ...news].join(" "),
			  ]
			: [
					__("Testing"),
					"orange",
					[__("Invoices only go to FBR's test system. They are not tax invoices."), ...news].join(
						" "
					),
			  ];
	},

	async test_connection(frm) {
		if (!(await fbr_e_invoicing.save_first(frm))) return;
		const result = await fbr_e_invoicing.call(
			"fbr_client.test_connection",
			{ company: frm.doc.name },
			__("Asking FBR...")
		);
		frappe.msgprint({
			title: __("Connection to FBR"),
			indicator: result.ok ? "green" : "red",
			message: fbr_e_invoicing.escape(result.message),
		});
	},

	async show_document_types(company) {
		const types = await fbr_e_invoicing.call("fbr_reference.get_document_types", { company }, " ");
		frappe.msgprint({
			title: __("Document Types FBR Accepts Today"),
			message: (types || []).length
				? fbr_e_invoicing.list(types.map((row) => row.label))
				: __("FBR did not answer. Try again later."),
		});
	},
});

frappe.ui.form.on("Company", {
	setup(frm) {
		frm.set_query("custom_fbr_advance_account", () => ({
			filters: {
				company: frm.doc.name,
				root_type: "Liability",
				is_group: 0,
				account_type: ["not in", ["Payable", "Receivable"]],
			},
		}));
		for (const field of [
			"custom_fbr_sales_tax_withheld_account",
			"custom_fbr_service_tax_withheld_account",
		]) {
			frm.set_query(field, () => ({
				filters: {
					company: frm.doc.name,
					root_type: "Liability",
					is_group: 0,
					account_type: ["not in", ["Payable", "Receivable"]],
				},
			}));
		}
	},

	// Tests end here, and that cannot be taken back.
	async before_save(frm) {
		const { custom_fbr_enabled, custom_fbr_mode, name } = frm.doc;
		if (frm.is_new() || !custom_fbr_enabled || custom_fbr_mode !== "Production") return;
		const { message: before } = await frappe.db.get_value("Company", name, [
			"custom_fbr_enabled",
			"custom_fbr_mode",
		]);
		if (cint(before.custom_fbr_enabled) && before.custom_fbr_mode === "Production") return;
		frappe.validated = await new Promise((resolve) => {
			frappe.confirm(
				fbr_e_invoicing.stack(
					fbr_e_invoicing.bold(__("Report the invoices of {0} to FBR from now on?", [name])),
					fbr_e_invoicing.escape(
						__(
							"Every invoice you submit becomes a tax invoice at FBR, and FBR limits what can be corrected later. What was accepted in the sandbox does not count."
						)
					)
				),
				() => resolve(true),
				() => resolve(false),
				__("Go Live")
			);
		});
	},

	refresh(frm) {
		fbr_e_invoicing.show_company_panel(frm);
		if (frm.is_new() || !frm.doc.custom_fbr_enabled) return;
		frm.add_custom_button(
			__("Software Declaration"),
			() => fbr_e_invoicing.print_declaration(frm.doc.name),
			__("FBR")
		);
		frm.add_custom_button(
			__("Document Types at FBR"),
			() => fbr_e_invoicing.show_document_types(frm.doc.name),
			__("FBR")
		);
	},
});
