// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

frappe.ui.form.on("FBR Logs", {
	refresh(frm) {
		if (
			[frm.doc.request_payload, frm.doc.response_data].some((text) => (text || "").startsWith("fbr1:"))
		) {
			frm.dashboard.set_headline(
				__(
					"This record cannot be decrypted. Either it was changed, or the encryption_key in site_config.json is not the one it was stored with."
				),
				"red"
			);
		}
		if (!frm.doc.digital_signature) return;
		frm.add_custom_button(__("Verify Signature"), async () => {
			const r = await frappe.call({
				method: "fbr_e_invoicing.api.fbr_signature.verify_signature",
				args: { log: frm.doc.name },
				freeze: true,
			});
			const signer = frappe.utils.escape_html(r.message.signed_by || "");
			frappe.msgprint({
				title: __("Digital Signature"),
				indicator: r.message.valid ? "green" : "red",
				message: r.message.valid
					? __("The invoice data is unchanged since {0} signed it.", [signer])
					: __("The signature does not match the invoice data."),
			});
		});
	},
});
