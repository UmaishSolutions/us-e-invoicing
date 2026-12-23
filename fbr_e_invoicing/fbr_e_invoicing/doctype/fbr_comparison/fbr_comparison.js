// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

// {% include "fbr_e_invoicing/public/js/fbr_actions.js" %}

frappe.ui.form.on("FBR Comparison", {
	setup(frm) {
		frm.set_query("company", () => ({ filters: { custom_fbr_enabled: 1 } }));
	},

	onload(frm) {
		if (!frm.is_new() || frm.doc.from_date) return;
		// Last month: the one that the next sales tax return is about.
		const start = frappe.datetime.month_start();
		frm.set_value("from_date", frappe.datetime.add_months(start, -1));
		frm.set_value("to_date", frappe.datetime.add_days(start, -1));
	},

	refresh(frm) {
		const columns = JSON.parse(frm.doc.columns || "[]");
		for (const fieldname of ["amount_column", "status_column"]) {
			frm.set_df_property(fieldname, "options", columns);
		}
		// The table with the same rows is easier to read. This one is for prints and exports.
		frm.toggle_display("differences", false);
		if (frm.is_new()) {
			frm.set_intro(
				__(
					"Download the list of invoices for this period from FBR's portal as an Excel or CSV file, and attach it here. It is compared as soon as you save."
				)
			);
			return;
		}
		fbr_e_invoicing.show_comparison(frm);
		frm.add_custom_button(__("Compare Again"), async () => {
			frm.dirty();
			await frm.save();
		});
		const suggested = (frm.doc.differences || []).filter((row) => row.suggested);
		if (suggested.length && frm.perm[0]?.write) {
			frm.add_custom_button(__("Enter Numbers ({0})", [suggested.length]), () =>
				fbr_e_invoicing.enter_suggested_numbers(frm, suggested)
			).addClass("btn-primary");
		}
	},
});

Object.assign(fbr_e_invoicing, {
	DIFFERENCE_COLORS: {
		"Only at FBR": "red",
		"Only in ERPNext": "red",
		"Not Reported": "red",
		"Status Differs": "orange",
		"Amount Differs": "orange",
	},

	show_comparison(frm) {
		const { listed_count, invoice_count, difference_count, match_count, result } = frm.doc;
		const { without_number_count } = frm.doc;
		const counts = [
			__("At FBR: {0}", [listed_count]),
			__("In ERPNext: {0}", [invoice_count]),
			__("Match: {0}", [match_count]),
			// Not every supplier reports to FBR yet, so these purchases are only counted.
			without_number_count && __("Without FBR Invoice Number: {0}", [without_number_count]),
		]
			.filter(Boolean)
			.join(" · ");
		const text =
			result === "Balanced"
				? __("FBR and ERPNext have the same invoices.")
				: __("Differences: {0}. The table says what to do about each.", [difference_count]);
		frm.set_intro(`${text} ${counts}`, result === "Balanced" ? "green" : "orange");
		fbr_e_invoicing.show_differences(frm);
	},

	show_differences(frm) {
		const { escape, link, pill, DIFFERENCE_COLORS } = fbr_e_invoicing;
		const money = (amount) => (amount ? format_currency(amount, frm.doc.currency) : "–");
		const listed = frm.doc.differences || [];
		const rows = listed.map((row) => {
			const invoice = row.document_name ? link(row.document_type, row.document_name) : "";
			const date = frappe.datetime.str_to_user(row.invoice_date);
			const about = [escape(row.party), date && `<span class="whitespace-nowrap">${date}</span>`];
			return `<tr>
				<td>${pill(__(row.kind), DIFFERENCE_COLORS[row.kind])}</td>
				<td style="min-width: 220px">
					<div>${invoice}</div>
					<div>${escape(row.number)}</div>
					<div class="text-muted small">${about.filter(Boolean).join(" · ")}</div>
				</td>
				<td class="text-right whitespace-nowrap">${money(row.amount_at_fbr)}</td>
				<td class="text-right whitespace-nowrap">${money(row.amount_here)}</td>
				<td>${escape(row.what_to_do)}</td>
			</tr>`;
		});
		const headings = [__("Difference"), __("Invoice"), __("At FBR"), __("In ERPNext"), __("What to Do")];
		const cells = headings.map(
			(text, index) => `<th class="${[2, 3].includes(index) ? "text-right" : ""}">${text}</th>`
		);
		const more =
			frm.doc.difference_count > listed.length
				? `<p class="text-muted">${__(
						"These are the first {0}. Correct them and compare again to see the others.",
						[listed.length]
				  )}</p>`
				: "";
		frm.get_field("differences_html").$wrapper.html(
			`<div class="table-responsive"><table class="table table-bordered">
				<thead><tr>${cells.join("")}</tr></thead>
				<tbody>${rows.join("")}</tbody>
			</table></div>${more}`
		);
	},

	enter_suggested_numbers(frm, rows) {
		const list = rows.map(
			(row) => `<tr>
				<td>${fbr_e_invoicing.link(row.document_type, row.document_name)}</td>
				<td>${fbr_e_invoicing.escape(row.party)}</td>
				<td>${fbr_e_invoicing.escape(row.number)}</td>
			</tr>`
		);
		const text =
			frm.doc.compare === "Purchases"
				? __("These Purchase Invoices get the FBR Invoice Number of their supplier:")
				: __(
						"These invoices count as reported to FBR from now on, with the number from the list. Nothing is sent."
				  );
		frappe.confirm(
			`<p>${text}</p><table class="table table-bordered small"><tbody>${list.join("")}</tbody></table>`,
			async () => {
				const r = await frm.call({ doc: frm.doc, method: "enter_suggested_numbers", freeze: true });
				// The answer brings the document along.
				frm.refresh();
				const { entered, skipped } = r.message;
				frappe.show_alert({ message: __("Numbers entered: {0}", [entered]), indicator: "green" });
				if (skipped.length) {
					frappe.msgprint({
						title: __("Not Entered"),
						indicator: "orange",
						message: fbr_e_invoicing.list(skipped.map(([name, reason]) => `${name}: ${reason}`)),
					});
				}
			}
		);
	},
});
