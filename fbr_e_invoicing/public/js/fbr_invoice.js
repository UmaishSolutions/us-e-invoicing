// The FBR part of the forms of Sales Invoices and POS Invoices.
// {% include "fbr_e_invoicing/public/js/fbr_rate.js" %}

Object.assign(fbr_e_invoicing, {
	invoice_events: {
		setup(frm) {
			// FBR's answer arrives in the background.
			frappe.realtime.on("fbr_update", (data) => {
				if (data.doctype !== frm.doctype || data.name !== frm.docname) return;
				if (!$(frm.wrapper).is(":visible")) return;
				if (frm.is_dirty()) {
					frappe.show_alert(__("There is news from FBR about this invoice. Save it to see more."));
				} else {
					frm.reload_doc();
				}
			});
		},

		refresh(frm) {
			fbr_e_invoicing.show_panel(frm);
			fbr_e_invoicing.add_buttons(frm);
		},

		async customer(frm) {
			const customer = frm.doc.customer;
			if (!customer) return;
			const r = await frappe.db.get_value("Customer", customer, "custom_province");
			if (frm.doc.customer !== customer) return;
			frm.set_value("custom_fbr_buyer_province", r.message?.custom_province || "");
		},

		// For a Company that sells services, the province of the buyer decides on the sales tax.
		async custom_fbr_buyer_province(frm) {
			const { company, custom_fbr_buyer_province: province, is_pos } = frm.doc;
			if (!company || !province || is_pos || frm.doc.docstatus) return;
			const taxes = await fbr_e_invoicing.call("fbr_validation.get_province_taxes", {
				company,
				province,
			});
			if (!taxes.tax_category) return;
			await fbr_e_invoicing.wait_for_erpnext(frm);
			if (frm.doc.custom_fbr_buyer_province !== province) return;
			if (frm.doc.tax_category !== taxes.tax_category) {
				await frm.set_value("tax_category", taxes.tax_category);
				await fbr_e_invoicing.wait_for_erpnext(frm);
			}
			if (taxes.taxes_and_charges) frm.set_value("taxes_and_charges", taxes.taxes_and_charges);
		},
	},

	// ERPNext fills in what it knows about a customer in several steps, the Tax Category among them.
	async wait_for_erpnext(frm) {
		for (let tries = 0; tries < 50; tries++) {
			await frappe.after_ajax();
			await frappe.timeout(0.1);
			if (!frm.updating_party_details && !frappe.request.ajax_count) return;
		}
	},

	// Everything that can be done with an invoice at FBR, and whether it makes sense right now.
	get_actions(frm) {
		const { doctype, docname, doc } = frm;
		const state = doc.__onload?.fbr;
		if (!state || frm.is_new()) return {};
		const reload = () => frm.reload_doc();
		const open = state.wanted && !state.reported && doc.docstatus < 2;
		const may_submit = frm.has_perm("submit");
		return {
			post: {
				label: __("Post to FBR"),
				show: state.can_post && may_submit,
				run: async () => {
					// FBR gets what is saved: a correction that is only typed would be lost.
					if (!(await fbr_e_invoicing.save_first(frm))) return;
					if (await fbr_e_invoicing.post(doctype, docname)) reload();
				},
			},
			check: {
				label: __("Check FBR Data"),
				show: open,
				run: async () => {
					if (!(await fbr_e_invoicing.save_first(frm))) return;
					fbr_e_invoicing.check(doctype, docname);
				},
			},
			validate: {
				label: __("Validate with FBR"),
				show: open && may_submit && !state.not_reportable_reason,
				run: async () => {
					if (!(await fbr_e_invoicing.save_first(frm))) return;
					fbr_e_invoicing.validate_with_fbr(doctype, docname);
				},
			},
			payload: {
				label: __("Show FBR Payload"),
				show: state.wanted && doc.docstatus < 2 && !state.not_reportable_reason,
				run: () => fbr_e_invoicing.show_payload(doctype, docname),
			},
			rate: {
				label: __("Rate and SRO"),
				show:
					open &&
					Boolean(frm.perm[0]?.write) &&
					(doc.items || []).some((row) => row.custom_sale_type),
				run: () => {
					const rows = doc.items.filter((row) => row.custom_sale_type);
					fbr_e_invoicing.choose_rate({
						company: doc.company,
						targets: rows.map((row) => ({
							label: `${row.idx}: ${row.item_name || row.item_code}, ${row.custom_sale_type}`,
							sale_type: row.custom_sale_type,
						})),
						apply: (index, values) =>
							frappe.model.set_value(rows[index].doctype, rows[index].name, values),
					});
				},
			},
			further_tax: {
				label: __("Add Further Tax"),
				show: state.further_tax_missing && !doc.is_return && Boolean(frm.perm[0]?.write),
				run: () => fbr_e_invoicing.add_further_tax(frm),
			},
			record_number: {
				label: __("Record FBR Invoice Number"),
				show:
					open &&
					may_submit &&
					doc.docstatus === 1 &&
					(state.unconfirmed ||
						(state.attempts || []).some((attempt) => attempt.status === "Error")),
				run: async () => {
					if (!(await fbr_e_invoicing.save_first(frm))) return;
					fbr_e_invoicing.record_number(doctype, docname, reload);
				},
			},
			record_correction: {
				label: __("Record FBR Correction"),
				show:
					(doc.docstatus === 1 || (doc.docstatus === 2 && state.production)) &&
					state.reported &&
					doc.custom_fbr_invoice_number &&
					!doc.custom_fbr_correction &&
					frm.has_perm("cancel"),
				run: async () => {
					if (!(await fbr_e_invoicing.save_first(frm))) return;
					fbr_e_invoicing.record_correction(doctype, docname, reload);
				},
			},
		};
	},

	async add_further_tax(frm) {
		const row = await fbr_e_invoicing.call("fbr_validation.get_further_tax_row", {
			company: frm.doc.company,
		});
		frm.add_child("taxes", row);
		frm.refresh_field("taxes");
		// The server calculates the invoice again when it is saved.
		if (!(await fbr_e_invoicing.save_first(frm))) return;
		frappe.show_alert({
			message: __("{0} is charged on all items. Look at the taxes before you submit.", [
				row.description,
			]),
			indicator: "blue",
		});
	},

	add_buttons(frm) {
		for (const { label, show, run } of Object.values(fbr_e_invoicing.get_actions(frm))) {
			if (show) frm.add_custom_button(label, run, __("FBR"));
		}
		// Next to Email, which is in the menu as well.
		if (frm.doc.docstatus === 1 && frappe.model.can_email(null, frm)) {
			frm.page.add_menu_item(__("Send by WhatsApp"), () => fbr_e_invoicing.send_by_whatsapp(frm));
		}
	},

	async send_by_whatsapp({ doctype, docname }) {
		// Browsers only let a click open a window, not the answer of the server.
		const tab = window.open("", "_blank");
		try {
			const url = await fbr_e_invoicing.call("fbr_share.get_whatsapp_link", { doctype, docname });
			if (!tab) {
				window.location.assign(url);
				return;
			}
			tab.opener = null;
			tab.location.replace(url);
		} catch (error) {
			tab?.close();
			throw error;
		}
	},

	// Where the invoice stands: {color, title, text, messages, warnings, actions, urgent}
	describe_state(frm) {
		const doc = frm.doc;
		const state = doc.__onload?.fbr;
		if (frm.is_new()) {
			return { color: "gray", title: __("Draft"), text: __("Save the invoice to have it checked.") };
		}
		if (!state) {
			const text = __("Company {0} does not use FBR Digital Invoicing.", [doc.company]);
			return { color: "gray", title: __("Not for FBR"), text };
		}
		return state.draft
			? fbr_e_invoicing.describe_draft(state)
			: fbr_e_invoicing.describe_submitted(doc, state);
	},

	describe_draft(state) {
		if (state.reported) {
			return {
				color: "blue",
				title: __("Already at FBR"),
				text: __(
					"This invoice replaces one that was edited in FBR's portal. It keeps the FBR Invoice Number and is not sent again."
				),
			};
		}
		if (!state.wanted) return fbr_e_invoicing.describe_unwanted();
		if (state.not_reportable_reason) {
			return { color: "gray", title: __("Not Sent to FBR"), text: state.not_reportable_reason };
		}
		if (state.errors.length) {
			return {
				color: "red",
				title: __("Not Ready for FBR"),
				text: __("FBR would not accept this invoice:"),
				list: state.errors,
				warnings: state.warnings,
			};
		}
		return {
			color: "green",
			title: __("Ready for FBR"),
			text: state.automatic
				? __("It is sent to FBR as soon as it is submitted.")
				: __("Submit it and then use Post to FBR."),
			warnings: state.warnings,
			actions: ["further_tax"],
		};
	},

	describe_unwanted() {
		return { color: "gray", title: __("Not for FBR"), text: __("Submit to FBR is not ticked.") };
	},

	describe_submitted(doc, state) {
		const { queue, messages } = state;
		const date = (value) => frappe.datetime.str_to_user(value);

		if (doc.custom_fbr_correction) {
			const cancelled = doc.custom_fbr_correction === "Cancelled";
			return {
				color: cancelled ? "gray" : "blue",
				title: cancelled ? __("Cancelled at FBR") : __("Edited at FBR"),
				text: [
					__("Recorded for {0}: {1}", [
						date(doc.custom_fbr_corrected_on),
						doc.custom_fbr_correction_reason,
					]),
					doc.docstatus === 1
						? cancelled
							? __("Cancel this invoice now as well.")
							: __("Cancel and amend it, and enter the details as they are at FBR now.")
						: "",
				].join("\n"),
			};
		}
		if (doc.docstatus === 2 && state.reported && state.production) {
			return {
				color: "orange",
				title: __("Still Valid at FBR"),
				text: __(
					"This invoice is only cancelled in ERPNext, and FBR still counts it as a sale. Cancel it in FBR's portal too, then record that here."
				),
				actions: ["record_correction"],
				urgent: true,
			};
		}
		if (state.reported) {
			const number = __("FBR Invoice Number {0}, {1}", [
				doc.custom_fbr_invoice_number,
				date(doc.custom_fbr_datetime),
			]);
			return state.production
				? { color: "green", title: __("Accepted by FBR"), text: number }
				: {
						color: "blue",
						title: __("Accepted by FBR's Test System"),
						text: `${number}\n${__("This was a test. The invoice is not a tax invoice.")}`,
				  };
		}
		if (doc.docstatus === 2) {
			return { color: "gray", title: __("Cancelled"), text: __("FBR never got this invoice.") };
		}
		if (state.unconfirmed) {
			return {
				color: "red",
				title: __("Look It Up in IRIS"),
				text: queue.error_message,
				actions: ["record_number", "post"],
				urgent: true,
			};
		}
		if (queue && queue.status === "Processing") {
			return { color: "blue", title: __("Being Sent"), text: __("FBR's answer is on its way.") };
		}
		if (queue && queue.status === "Pending") {
			const next = queue.next_retry_at > frappe.datetime.system_datetime();
			return {
				color: "blue",
				title: __("Waiting to Be Sent"),
				text: [
					state.waiting_for || queue.error_message,
					next ? __("Next attempt: {0}", [date(queue.next_retry_at)]) : "",
				]
					.filter(Boolean)
					.join("\n"),
				actions: ["post"],
			};
		}
		if (!state.wanted) return fbr_e_invoicing.describe_unwanted();
		if (state.not_reportable_reason) {
			return { color: "gray", title: __("Not Sent to FBR"), text: state.not_reportable_reason };
		}
		if (doc.custom_fbr_status === "Invalid") {
			return {
				color: "red",
				title: __("Rejected by FBR"),
				text: __(
					"Correct the cause, then send the invoice again. To change taxes or amounts, cancel and amend it."
				),
				messages,
				actions: ["post"],
				urgent: true,
			};
		}
		if (doc.custom_fbr_status === "Error" || (queue && queue.status === "Failed")) {
			return {
				color: "orange",
				title: __("Could Not Be Reported"),
				text: messages.length ? "" : queue?.error_message,
				messages,
				actions: ["post", "record_number"],
				urgent: true,
			};
		}
		return {
			color: "orange",
			title: __("Not Reported Yet"),
			text: state.test_result
				? __("Only FBR's test system has accepted this invoice. It is not a tax invoice.")
				: "",
			actions: ["post"],
			urgent: true,
		};
	},

	show_panel(frm) {
		const $panel = frm.fields_dict.custom_fbr_panel?.$wrapper;
		if (!$panel) return;
		const view = fbr_e_invoicing.describe_state(frm);
		const actions = fbr_e_invoicing.get_actions(frm);
		const buttons = (view.actions || []).map((name) => actions[name]).filter((action) => action?.show);
		const $content = $(
			fbr_e_invoicing.stack(
				fbr_e_invoicing.badge(view.title, view.color),
				fbr_e_invoicing.as_html(view.text),
				fbr_e_invoicing.get_message_list(view.messages),
				view.list && fbr_e_invoicing.list(view.list),
				...fbr_e_invoicing.get_warnings(view.warnings),
				buttons.length && `<div class="fbr-buttons"></div>`,
				...fbr_e_invoicing.get_attempts(frm.doc.__onload?.fbr?.attempts)
			)
		).addClass("fbr-panel");
		$content
			.find(".fbr-buttons")
			.append(buttons.map(({ label, run }) => fbr_e_invoicing.button({ label, onclick: run })));
		$panel.empty().append($content);
		if (view.urgent) fbr_e_invoicing.show_headline(frm, view);
	},

	get_attempts(attempts) {
		if (!(attempts || []).length) return [];
		const colors = { Success: "green", Invalid: "red", Error: "orange", Edited: "blue" };
		const rows = attempts.map((attempt) => {
			const time = frappe.datetime.str_to_user(attempt.submitted_at);
			const href = frappe.utils.get_form_link("FBR Logs", attempt.name);
			const sandbox = attempt.sandbox ? ` <span class="fbr-note">${__("Sandbox")}</span>` : "";
			return [
				`<a class="whitespace-nowrap" href="${href}">${fbr_e_invoicing.escape(time)}</a>`,
				fbr_e_invoicing.badge(__(attempt.status), colors[attempt.status]) + sandbox,
				fbr_e_invoicing.as_html(attempt.validation_errors),
			];
		});
		const headings = [__("Last Attempts"), __("Result"), __("Message")];
		return [fbr_e_invoicing.table(rows, { headings })];
	},

	// An invoice that FBR does not have says so at the top of the form.
	show_headline(frm, view) {
		const first = view.messages?.[0]?.text || cstr(view.text).split("\n")[0];
		const $message = $(`<span>${fbr_e_invoicing.bold(`FBR: ${view.title}.`)}
			${fbr_e_invoicing.escape(first)}
			<a href="#" class="underline">${__("Show")}</a></span>`);
		const $headline = frm.layout.message;
		$headline.find(".fbr-headline").remove();
		frm.dashboard.set_headline(`<div class="fbr-headline"></div>`, view.color, true);
		$headline.find(".fbr-headline").last().append($message);
		$message.find("a").on("click", (event) => {
			event.preventDefault();
			frm.scroll_to_field("custom_fbr_panel", false);
		});
	},
});
