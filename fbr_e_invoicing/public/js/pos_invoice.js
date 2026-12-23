// {% include "fbr_e_invoicing/public/js/fbr_invoice.js" %}
// {% include "fbr_e_invoicing/public/js/fbr_retail_price.js" %}

frappe.ui.form.on("POS Invoice", fbr_e_invoicing.invoice_events);
fbr_e_invoicing.tax_retail_price("POS Invoice");
