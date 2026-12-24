// The FBR part of the forms and lists of Customers and Suppliers.
// {% include "fbr_e_invoicing/public/js/fbr_actions.js" %}

Object.assign(fbr_e_invoicing, {
	TAXPAYER_COLORS: { Active: "green", Inactive: "red", "Not Registered": "orange" },
	FILER_COLORS: { Filer: "green", "Likely Non-Filer": "orange", "Non-Filer": "red" },

	sales_tax_pill(status) {
		return status ? fbr_e_invoicing.pill(__(status), fbr_e_invoicing.TAXPAYER_COLORS[status]) : "";
	},

	filer_pill(status) {
		return status ? fbr_e_invoicing.pill(__(status), fbr_e_invoicing.FILER_COLORS[status]) : "";
	},

	// Where the Filer Status comes from, or why there is none.
	explain_filer_status(party) {
		if (party.filer_date) {
			return __("entered by hand on {0}", [frappe.datetime.str_to_user(party.filer_date)]);
		}
		if (party.filer) return __("concluded from the sales tax status");
		return party.sales_tax ? __("FBR's interface only answers about sales tax") : "";
	},

	// Ask FBR now, instead of waiting for the weekly check.
	async check_taxpayers(doctype, names) {
		const answer = await fbr_e_invoicing.call(
			"fbr_taxpayer.check_taxpayers",
			{ doctype, names },
			__("Asking FBR...")
		);
		const single = names.length === 1 && answer.results.length === 1;
		const notes = [];
		if (!answer.has_token) {
			notes.push(__("FBR was not asked: no Company has a token for FBR yet."));
		} else if (answer.silent || (single && !answer.results[0].answered)) {
			notes.push(__("FBR does not answer right now. Try again later."));
		}
		if (answer.queued) {
			notes.push(__("FBR is being asked about {0} more in the background.", [answer.queued]));
		}
		const content = single
			? fbr_e_invoicing.describe_party(answer.results[0])
			: fbr_e_invoicing.list_parties(doctype, answer.results);
		const text = notes.map((note) => `<div class="text-muted mt-2">${note}</div>`).join("");
		frappe.msgprint({
			title: single ? cstr(answer.results[0].title) : __("Taxpayer Status"),
			message: content + text,
			wide: true,
		});
	},

	// Everything that is known about one customer or supplier.
	describe_party(party) {
		if (!party.has_number) {
			return (
				fbr_e_invoicing.advise(party.advice) ||
				__("There is no Pakistani NTN or CNIC that FBR could be asked about.")
			);
		}
		const unknown = `<span class="text-muted">${__("No answer")}</span>`;
		const rows = party.answers.map((answer) => {
			// FBR does not say whether it can be asked with an STN, so a "no" means nothing.
			const unclear = answer.kind === "STN" && answer.registration !== "Registered";
			const registration = answer.registration
				? fbr_e_invoicing.pill(
						__(answer.registration),
						answer.registration === "Registered" ? "green" : unclear ? "gray" : "orange"
				  )
				: unknown;
			const active = answer.sales_tax
				? unclear
					? fbr_e_invoicing.pill(__(answer.sales_tax), "gray")
					: fbr_e_invoicing.sales_tax_pill(answer.sales_tax)
				: unknown;
			return `<tr>
				<td>${__(answer.kind)} ${fbr_e_invoicing.escape(answer.number)}</td>
				<td>${registration}</td>
				<td>${active}</td>
			</tr>`;
		});
		const answers = rows.length
			? `<table class="table table-bordered mt-3">
				<thead><tr>
					<th>${__("FBR Was Asked About")}</th>
					<th>${__("Registered for Sales Tax")}</th>
					<th>${__("Active Taxpayers List (Sales Tax)")}</th>
				</tr></thead>
				<tbody>${rows.join("")}</tbody>
			</table>`
			: "";
		const facts = [
			[__("Sales Tax"), fbr_e_invoicing.sales_tax_pill(party.sales_tax), ""],
			[
				__("Income Tax"),
				fbr_e_invoicing.filer_pill(party.filer),
				fbr_e_invoicing.explain_filer_status(party),
			],
		].map(
			([label, value, note]) =>
				`<div class="mb-2"><span style="display: inline-block; min-width: 110px">${label}</span>${
					value || `<span class="text-muted">${__("Not known")}</span>`
				}${note && ` <span class="text-muted">(${note})</span>`}</div>`
		);
		return facts.join("") + answers + fbr_e_invoicing.advise(party.advice);
	},

	advise(sentences) {
		if (!sentences.length) return "";
		return `<div class="mt-3">${__("What to do:")}</div>${fbr_e_invoicing.list(sentences)}`;
	},

	list_parties(doctype, parties) {
		if (!parties.length) return "";
		const rows = parties.map(
			(party) => `<tr>
				<td>${frappe.utils.get_form_link(
					doctype,
					party.name,
					true,
					fbr_e_invoicing.escape(party.title || party.name)
				)}</td>
				<td>${fbr_e_invoicing.sales_tax_pill(party.sales_tax)}</td>
				<td>${fbr_e_invoicing.filer_pill(party.filer)}</td>
				<td>${fbr_e_invoicing.escape(party.advice.join(" "))}</td>
			</tr>`
		);
		return `<table class="table table-bordered">
			<thead><tr>
				<th>${__(doctype)}</th>
				<th>${__("Sales Tax")}</th>
				<th>${__("Income Tax")}</th>
				<th>${__("What to Do")}</th>
			</tr></thead>
			<tbody>${rows.join("")}</tbody>
		</table>`;
	},

	show_party_status(frm) {
		const { custom_fbr_taxpayer_status: sales_tax, custom_fbr_filer_status: filer } = frm.doc;
		const show = (text, color) => frm.dashboard.add_indicator(text, color).attr("data-fbr-status", 1);
		frm.dashboard.stats_area_row.find("[data-fbr-status]").remove();
		if (sales_tax) {
			show(__("Sales Tax: {0}", [__(sales_tax)]), fbr_e_invoicing.TAXPAYER_COLORS[sales_tax]);
		}
		if (filer) show(__("Income Tax: {0}", [__(filer)]), fbr_e_invoicing.FILER_COLORS[filer]);
	},

	async check_party(frm) {
		await fbr_e_invoicing.check_taxpayers(frm.doctype, [frm.docname]);
		await frm.reload_doc();
	},

	party_events: {
		refresh(frm) {
			if (frm.is_new()) return;
			fbr_e_invoicing.show_party_status(frm);
			if (!frm.perm[0]?.write) return;
			frm.add_custom_button(
				__("Check Taxpayer Status"),
				() => {
					if (!frm.is_dirty()) return fbr_e_invoicing.check_party(frm);
					// `after_save` goes on from here, also if a field has to be filled in first.
					frm.fbr_check_after_save = frm.docname;
					frm.save();
				},
				__("Actions")
			);
		},

		// Ask FBR about new numbers right away. Nobody has to wait for it.
		async after_save(frm) {
			const asked = frm.fbr_check_after_save === frm.docname;
			frm.fbr_check_after_save = "";
			if (asked) return fbr_e_invoicing.check_party(frm);
			const doc = frappe.get_doc(frm.doctype, frm.docname);
			const numbers = ["tax_id", "ntn", "nic", "custom_cnic", "stn", "custom_stn"];
			if (doc.custom_fbr_checked_on || !numbers.some((field) => doc[field])) return;
			const saved = { ...doc };
			const found = await frappe.xcall("fbr_e_invoicing.api.fbr_taxpayer.check_new_numbers", {
				doctype: doc.doctype,
				name: doc.name,
			});
			if (!found?.custom_fbr_checked_on) return;
			for (const [field, value] of Object.entries(found)) {
				// What somebody has changed since then stays.
				if (doc[field] === saved[field]) doc[field] = value;
			}
			// The form may show somebody else by now.
			if (frm.doc !== doc) return;
			// Nothing else is drawn again: somebody may be writing already.
			Object.keys(found).forEach((field) => frm.refresh_field(field));
			frm.layout.refresh_dependency();
			fbr_e_invoicing.show_party_status(frm);
		},
	},

	// Adds to the list settings of ERPNext.
	extend_party_list(doctype) {
		const settings = (frappe.listview_settings[doctype] = frappe.listview_settings[doctype] || {});
		if (settings.has_fbr) return;
		settings.has_fbr = true;
		settings.formatters = {
			...settings.formatters,
			custom_fbr_taxpayer_status: (value) => fbr_e_invoicing.sales_tax_pill(value),
			custom_fbr_filer_status: (value) => fbr_e_invoicing.filer_pill(value),
		};
		const onload = settings.onload;
		settings.onload = function (listview) {
			if (onload) onload.call(this, listview);
			if (!frappe.model.can_write(doctype)) return;
			listview.page.add_action_item(__("Check Taxpayer Status"), async () => {
				await fbr_e_invoicing.check_taxpayers(doctype, listview.get_checked_items(true));
				listview.clear_checked_items();
				listview.refresh();
			});
		};
	},
});
