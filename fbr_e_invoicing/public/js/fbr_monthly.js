// What the forms about one month of a Company share: the sales tax return, and the statements for it.
// {% include "fbr_e_invoicing/public/js/fbr_actions.js" %}

Object.assign(fbr_e_invoicing, {
	MONTHLY_FORM: {
		setup(frm) {
			frm.set_query("company", () => ({ filters: { custom_fbr_enabled: 1 } }));
		},

		onload(frm) {
			// The month that is due next.
			if (frm.is_new() && !frm.doc.from_date) {
				frm.set_value("from_date", frappe.datetime.add_months(frappe.datetime.month_start(), -1));
			}
		},
	},

	// What to check, as a list. The field with the same sentences is for exports.
	show_notes(frm) {
		frm.toggle_display("to_check", false);
		const notes = (frm.doc.to_check || "").split("\n").filter(Boolean);
		frm.get_field("check_html").$wrapper.html(notes.length ? fbr_e_invoicing.list(notes) : "");
	},

	// A statement that is a part of the return. `first`: what happens when it is saved.
	show_statement(frm, { first, outdated, annexes, table }) {
		if (frm.is_new()) {
			frm.toggle_display("to_check", false);
			frm.set_intro(first);
			return;
		}
		fbr_e_invoicing.show_notes(frm);
		const { company, from_date, to_date, docstatus } = frm.doc;
		if (docstatus === 2) return;
		if (frm.doc.__onload?.is_outdated) {
			const advice = docstatus
				? __("If the statement is wrong now, cancel and amend it.")
				: __("Use Fill In Again, or change the rows.");
			frm.set_intro(`${outdated} ${advice}`, "orange");
		} else if (!docstatus) {
			frm.set_intro(
				__("Submit it once it is right. The sales tax return takes its figures only then.")
			);
		}
		for (const [label, annex] of annexes) {
			const route_options = { company, from_date, to_date, annex };
			frm.add_custom_button(
				label,
				() => frappe.set_route("query-report", "FBR Return Annexes", route_options),
				__("Show")
			);
		}
		if (docstatus || !frm.perm[0]?.write) return;
		frm.add_custom_button(__("Fill In Again"), () =>
			frappe.confirm(__("Replace the rows? What you have changed in them is lost."), async () => {
				frm.clear_table(table);
				frm.dirty();
				await frm.save();
			})
		);
	},
});
