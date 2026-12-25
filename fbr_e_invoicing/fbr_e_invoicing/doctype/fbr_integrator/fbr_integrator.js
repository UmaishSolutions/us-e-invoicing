// Copyright (c) 2027, Umaish Solutions and contributors
// For license information, please see license.txt

frappe.ui.form.on("FBR Integrator", {
	refresh(frm) {
		frm.set_intro(
			__(
				"PRAL gives the tokens only to the licensed integrator you have chosen in IRIS. Its addresses belong here, and its key for you on the FBR tab of the Company. If PRAL itself is your integrator, you need no record here."
			)
		);
	},
});
