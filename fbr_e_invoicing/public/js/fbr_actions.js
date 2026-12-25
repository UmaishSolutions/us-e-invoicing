// What several forms, lists and pages of this app need. They pull it in with an include statement,
// so the app needs no build step. The statement stands in a comment for the sake of linters, and
// takes the first line of the included file along: that line has to stay a comment.
//
// Frappe joins the scripts of all apps for a form into one, so everything here is in one namespace.
// {% include "fbr_e_invoicing/public/js/fbr_ui.js" %}

Object.assign(fbr_e_invoicing, {
	STATUS_COLORS: {
		Valid: "green",
		Invalid: "red",
		Error: "orange",
		Cancelled: "gray",
		Edited: "blue",
		"Paid in Advance": "blue",
		"Advance, No Invoice": "orange",
	},

	as_html(text) {
		return fbr_e_invoicing.escape(text).replace(/\n/g, "<br>");
	},

	bold(text) {
		return `<b>${fbr_e_invoicing.escape(text)}</b>`;
	},

	list(messages) {
		const rows = messages.map((text) => `<li>${fbr_e_invoicing.as_html(strip_html(text))}</li>`);
		return `<ul>${rows.join("")}</ul>`;
	},

	// Blocks of HTML below each other. Empty ones are left out. A sentence may begin with a bold word,
	// and stays one block.
	stack(...blocks) {
		const rows = blocks
			.filter(Boolean)
			.map((block) => (/^<(div|dl|p|span|ul)\b/.test(block) ? block : `<div>${block}</div>`));
		return `<div class="fbr-stack">${rows.join("")}</div>`;
	},

	// The FBR Status of an invoice. What FBR's test system accepted is not a tax invoice.
	status_badge(status, sandbox) {
		if (!status) return "";
		if (cint(sandbox)) return fbr_e_invoicing.badge(__("{0} (Test)", [__(status)]), "blue");
		return fbr_e_invoicing.badge(__(status), fbr_e_invoicing.STATUS_COLORS[status]);
	},

	// What the licensed integrator gets signed, with the evidence of the tests.
	print_declaration(company) {
		frappe.utils.print("Company", company, "FBR Software Declaration", "", frappe.boot.lang);
	},

	link(doctype, name, label = name) {
		return frappe.utils.get_form_link(doctype, name, true, fbr_e_invoicing.escape(label));
	},

	// What is left to set up. `steps` comes from `fbr_setup.get_setup_steps`. While a Company is
	// still testing, it helps to see what is done as well.
	show_steps($parent, steps, production) {
		const open = steps.filter((step) => !step.done);
		$parent.empty().toggleClass("hide", !open.length);
		if (!open.length) return;
		if (!production) $parent.append(fbr_e_invoicing.progress(steps.length - open.length, steps.length));
		$parent.append(
			fbr_e_invoicing.checklist(
				(production ? open : steps).map((step) => ({
					state: step.done ? "done" : "open",
					title: step.title,
					help: step.done ? "" : step.help,
					route: step.route,
					onclick: () => fbr_e_invoicing.open_step(step),
				}))
			)
		);
	},

	// Go to the field of a step, also when its form is open already.
	async open_step({ route, field }) {
		await frappe.set_route(...route);
		if (!field) return;
		const [, doctype, name] = route;
		for (let tries = 0; tries < 50; tries++) {
			await frappe.after_ajax();
			const frm = frappe.container.page?.frm;
			if (frm?.doctype === doctype && frm.docname === name && frm.scroll_to_field(field) !== false) {
				return;
			}
			await frappe.timeout(0.1);
		}
	},

	// Save what was typed before something works with the saved document. Returns whether it is
	// saved: Frappe's own promise says nothing about a refusal, and a missing field leaves it open.
	async save_first(frm) {
		if (frm.is_dirty()) await frm.save(frm.doc.docstatus === 1 ? "Update" : "Save");
		return !frm.is_dirty();
	},

	// One of the app's own methods, `fbr_queue.post_invoice_to_fbr` for example.
	async call(method, args = {}, freeze_message = "") {
		const r = await frappe.call({
			method: `fbr_e_invoicing.api.${method}`,
			args,
			freeze: Boolean(freeze_message),
			freeze_message,
		});
		return r.message;
	},

	// ------------------------------------------------------------ sending

	// Send one invoice now, and return whether it was. FBR may have it already if an answer was
	// lost, also since the form was opened. So the server says when to ask.
	async post(doctype, docname) {
		const post = async (confirmed) => {
			const { state } = await fbr_e_invoicing.call(
				"fbr_queue.post_invoice_to_fbr",
				{ doctype, docname, confirmed },
				__("Adding the invoice to the queue...")
			);
			return state;
		};
		let state = await post(false);
		if (state === "needs_attention") {
			if (!(await fbr_e_invoicing.confirm_second_post(docname))) return false;
			state = await post(true);
		}
		const [message, indicator] = {
			queued: [__("{0} is on its way to FBR.", [docname]), "blue"],
			processing: [__("{0} is being sent right now.", [docname]), "blue"],
			already_submitted: [__("FBR already has {0}.", [docname]), "green"],
		}[state];
		frappe.show_alert({ message, indicator });
		return true;
	},

	confirm_second_post(...docnames) {
		return new Promise((resolve) => {
			const dialog = frappe.warn(
				docnames.length === 1
					? __("FBR may already have this invoice")
					: __("FBR may already have these invoices"),
				docnames.length === 1
					? __(
							"The answer to the last attempt for {0} was lost. Look the invoice up in IRIS first. If it is there, use Record FBR Invoice Number. Sent again, it would be reported twice.",
							[fbr_e_invoicing.bold(docnames[0])]
					  )
					: __(
							"The answers to the last attempts for {0} invoices were lost. Look up each of them in IRIS first. For those that are there, use Record FBR Invoice Number. Sent again, they would be reported twice.",
							[docnames.length]
					  ),
				() => resolve(true),
				docnames.length === 1
					? __("It Is Not in IRIS, Send Again")
					: __("They Are Not in IRIS, Send Again")
			);
			dialog.on_hide = () => resolve(false);
		});
	},

	// For the settings of a report whose rows can be ticked.
	report_with_ticks: {
		get_datatable_options(options) {
			return Object.assign(options, { checkboxColumn: true });
		},
		after_refresh(report) {
			// The report would keep the ticks at places where other rows are now.
			report.datatable?.rowmanager.checkAll(false);
		},
	},

	// The rows of a report that are ticked, without a total at the end.
	get_ticked_rows(report) {
		const indexes = report.datatable?.rowmanager.getCheckedRows() || [];
		return indexes.map((index) => report.data[index]).filter(Boolean);
	},

	// Send several invoices now. `rows`: [{doctype, name}]. `confirmed`: somebody has looked them up in
	// IRIS, and FBR does not have them.
	async post_many(rows, confirmed = false) {
		const queued = [];
		const skipped = [];
		try {
			for (const doctype of new Set(rows.map((row) => row.doctype))) {
				const docnames = rows.filter((row) => row.doctype === doctype).map((row) => row.name);
				// A request must not take too long.
				for (let start = 0; start < docnames.length; start += 100) {
					const result = await fbr_e_invoicing.call(
						"fbr_queue.post_invoices_to_fbr",
						{ doctype, docnames: docnames.slice(start, start + 100), confirmed },
						__("Adding the invoices to the queue...")
					);
					queued.push(...result.queued);
					skipped.push(...result.skipped);
				}
			}
		} finally {
			// Also if a later request failed: the first invoices are on their way already.
			fbr_e_invoicing.show_queued({ queued, skipped });
		}
	},

	// What became of several invoices: how many are being sent, and why the others are not.
	show_queued({ queued, skipped }) {
		if (queued.length) {
			const message =
				queued.length === 1
					? __("1 invoice is on its way to FBR.")
					: __("{0} invoices are on their way to FBR.", [queued.length]);
			frappe.show_alert({ message, indicator: "blue" });
		}
		if (!skipped.length) return;
		frappe.msgprint({
			title: __("{0} Not Sent", [skipped.length]),
			indicator: "orange",
			message: fbr_e_invoicing.table(
				skipped.map((row) => [
					fbr_e_invoicing.link(row.doctype, row.name),
					fbr_e_invoicing.escape(strip_html(row.reason)),
				])
			),
			wide: true,
		});
	},

	// ------------------------------------------------------------ checking

	// Check an invoice here, without asking FBR.
	async check(doctype, docname) {
		const result = await fbr_e_invoicing.call(
			"fbr_validation.validate_fbr_document",
			{ doctype, docname },
			__("Checking...")
		);
		fbr_e_invoicing.show_result(result, {
			title: __("FBR Data"),
			good: __("Nothing is missing. FBR has not been asked."),
			bad: __("FBR would not accept this invoice:"),
		});
	},

	// Let FBR check an invoice. It is not recorded there.
	async validate_with_fbr(doctype, docname) {
		const result = await fbr_e_invoicing.call(
			"fbr_submission.validate_with_fbr",
			{ doctype, docname },
			__("Asking FBR...")
		);
		fbr_e_invoicing.show_result(result, {
			title: __("FBR's Validation"),
			good: __("FBR would accept this invoice. It has not been reported yet."),
			bad: __("FBR would not accept this invoice:"),
		});
	},

	show_result(result, texts) {
		const warnings = result.warnings || [];
		const problems = result.valid
			? ""
			: fbr_e_invoicing.get_message_list(result.messages) || fbr_e_invoicing.list(result.errors);
		frappe.msgprint({
			title: texts.title,
			indicator: !result.valid ? "red" : warnings.length ? "orange" : "green",
			message: fbr_e_invoicing.stack(
				result.valid ? texts.good : texts.bad,
				problems,
				...fbr_e_invoicing.get_warnings(warnings)
			),
		});
	},

	get_warnings(warnings) {
		return (warnings || []).length ? [__("Please check:"), fbr_e_invoicing.list(warnings)] : [];
	},

	// FBR's messages with a hint where to look. `messages` comes from `fbr_errors.get_messages`.
	get_message_list(messages) {
		if (!(messages || []).length) return "";
		const rows = messages.map((message) => {
			const row = message.item ? `${__("Row {0}", [message.item])}: ` : "";
			const code = message.code
				? ` <span class="fbr-note">(${fbr_e_invoicing.escape(message.code)})</span>`
				: "";
			const hint = message.hint
				? `<div class="fbr-note">${fbr_e_invoicing.escape(message.hint)}</div>`
				: "";
			return `<li>${row}${fbr_e_invoicing.escape(message.text)}${code}${hint}</li>`;
		});
		return `<ul>${rows.join("")}</ul>`;
	},

	async show_payload(doctype, docname) {
		const payload = await fbr_e_invoicing.call("build_fbr_payload.get_payload_preview", {
			doctype,
			docname,
		});
		const text = JSON.stringify(payload, null, 2);
		const dialog = new frappe.ui.Dialog({
			title: __("What Is Sent to FBR"),
			size: "large",
			fields: [
				{ fieldname: "payload", fieldtype: "Code", options: "JSON", read_only: 1, default: text },
			],
			primary_action_label: __("Copy"),
			primary_action: () => frappe.utils.copy_to_clipboard(text),
		});
		dialog.show();
	},

	// ------------------------------------------------------------ recording what happened at FBR

	// FBR has the invoice, but its answer was lost: enter the number as it is in IRIS.
	record_number(doctype, docname, done) {
		const dialog = new frappe.ui.Dialog({
			title: __("Record FBR Invoice Number"),
			fields: [
				{
					fieldtype: "HTML",
					options: `<p>${__(
						"For an invoice that FBR has recorded, but whose answer did not arrive here. Look up {0} in IRIS and copy its number. Nothing is sent to FBR.",
						[fbr_e_invoicing.bold(docname)]
					)}</p>`,
				},
				{
					fieldname: "fbr_invoice_number",
					fieldtype: "Data",
					label: __("FBR Invoice Number"),
					reqd: 1,
					change: () => fbr_e_invoicing.set_date_from_number(dialog),
				},
				{
					fieldname: "generated_on",
					fieldtype: "Datetime",
					label: __("FBR Date and Time"),
					description: __("Filled in from the number."),
					reqd: 1,
				},
			],
			primary_action_label: __("Record"),
			async primary_action(values) {
				await fbr_e_invoicing.call(
					"fbr_submission.record_fbr_invoice_number",
					{ doctype, docname, ...values },
					__("Saving...")
				);
				dialog.hide();
				frappe.show_alert({
					message: __("{0} now has its FBR Invoice Number.", [docname]),
					indicator: "green",
				});
				if (done) done();
			},
		});
		dialog.show();
	},

	// The last 13 digits of the number are the time in milliseconds.
	set_date_from_number(dialog) {
		const match = cstr(dialog.get_value("fbr_invoice_number"))
			.trim()
			.match(/DI(\d{13})$/i);
		if (!match) return;
		const time = moment.tz(cint(match[1]), frappe.boot.time_zone.system);
		dialog.set_value("generated_on", time.format(frappe.defaultDatetimeFormat));
	},

	// The invoice was cancelled or edited in FBR's own portal.
	async record_correction(doctype, docname, done) {
		const info = await fbr_e_invoicing.call("fbr_correction.get_correction_info", { doctype, docname });
		const dialog = new frappe.ui.Dialog({
			title: __("Record FBR Correction"),
			fields: [
				{
					fieldtype: "HTML",
					options: `<p>${__(
						"FBR has no interface for corrections. Cancel or edit the invoice in FBR's portal first, then record it here."
					)}</p><p class="fbr-note">${fbr_e_invoicing.escape(info.message)}</p>`,
				},
				{ fieldtype: "Section Break" },
				{
					fieldname: "correction",
					fieldtype: "Select",
					label: __("In FBR's Portal the Invoice Was"),
					options: [
						{ value: "Cancelled", label: __("Cancelled") },
						{ value: "Edited", label: __("Edited") },
					],
					default: "Cancelled",
					reqd: 1,
				},
				{
					fieldname: "corrected_on",
					fieldtype: "Datetime",
					label: __("On"),
					default: frappe.datetime.system_datetime(),
					reqd: 1,
				},
				{ fieldtype: "Column Break" },
				{
					fieldname: "corrected_value",
					fieldtype: "Float",
					label: __("Value of the Corrected Items Excluding Sales Tax"),
					default: info.value,
					depends_on: "eval:doc.correction === 'Edited'",
				},
				{
					fieldname: "approval_reference",
					fieldtype: "Data",
					label: __("Commissioner Approval Reference"),
					description: __("Required more than 72 hours after the invoice was generated."),
				},
				{ fieldtype: "Section Break" },
				{ fieldname: "reason", fieldtype: "Small Text", label: __("Reason"), reqd: 1 },
			],
			primary_action_label: __("Record"),
			async primary_action(values) {
				await fbr_e_invoicing.call(
					"fbr_correction.record_fbr_correction",
					{ doctype, docname, ...values },
					__("Saving...")
				);
				dialog.hide();
				if (done) done();
			},
		});
		dialog.show();
	},
});
