// {% include "fbr_e_invoicing/public/js/fbr_actions.js" %}

Object.assign(fbr_e_invoicing, {
	// The top of the FBR tab: what this Company does with FBR, and what is missing for it.
	async show_company_panel(frm) {
		const $panel = frm.fields_dict.custom_fbr_stats_html?.$wrapper;
		if (!$panel) return;
		const company = frm.doc.name;
		if (frm.is_new()) {
			$panel.html(`<p class="text-muted">${__("Save the Company first.")}</p>`);
			return;
		}
		const status = await fbr_e_invoicing.call("fbr_dashboard.get_company_status", { company });
		if (frm.doc.name !== company) return;

		const [label, color, text] = fbr_e_invoicing.describe_company(status);
		const notices = status.notices.map((notice) => notice.text);
		$panel.html(`<div class="mb-4">
			${fbr_e_invoicing.pill(label, color)}
			<div class="mt-2">${fbr_e_invoicing.escape(text)}</div>
			${notices.length ? `<div class="mt-3">${__("Please check:")}</div>${fbr_e_invoicing.list(notices)}` : ""}
			<div class="fbr-buttons mt-3"></div>
			<div class="fbr-steps mt-4"></div>
		</div>`);
		if (status.enabled) {
			const $buttons = $panel.find(".fbr-buttons");
			const add = (name, action) =>
				$(`<button type="button" class="btn btn-default btn-sm mr-2">${name}</button>`)
					.appendTo($buttons)
					.on("click", action);
			if (status.may_open_dashboard) {
				add(__("Open FBR Dashboard"), () => frappe.set_route("fbr-dashboard", { company }));
			}
			if (status.steps.length) {
				add(__("Test Connection"), () => fbr_e_invoicing.test_connection(frm));
			}
		}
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
	},

	refresh(frm) {
		fbr_e_invoicing.show_company_panel(frm);
		if (frm.is_new() || !frm.doc.custom_fbr_enabled) return;
		frm.add_custom_button(
			__("Document Types at FBR"),
			() => fbr_e_invoicing.show_document_types(frm.doc.name),
			__("FBR")
		);
	},
});
