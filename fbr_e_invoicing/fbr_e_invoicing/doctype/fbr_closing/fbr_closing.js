// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

frappe.ui.form.on("FBR Closing", {
	refresh(frm) {
		if (frm.doc.docstatus !== 1) return;
		frm.add_custom_button(__("Verify Records"), async () => {
			const r = await frm.call({ doc: frm.doc, method: "verify_records", freeze: true });
			const problems = (r.message || []).map((text) => frappe.utils.escape_html(text));
			frappe.msgprint({
				title: __("Records Sent to FBR"),
				indicator: problems.length ? "red" : "green",
				message: problems.length
					? problems.join("<br>")
					: __("All records of this period are as they were when it was closed."),
			});
		});
	},
});
