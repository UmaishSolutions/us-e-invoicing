from fbr_e_invoicing import __version__ as app_version

app_name = "fbr_e_invoicing"
app_title = "Pak Compliance"
app_publisher = "Umaish Solutions"
app_description = "FBR digital invoicing for ERPNext"
app_email = "UmaishSolutions@users.noreply.github.com"
app_license = "mit"
required_apps = ["erpnext"]

# Every whitelisted method must declare its argument types.
require_type_annotated_api_methods = True

# An app of its own on the desk. Its modules and their order are in `dock/`. There is no
# `app_logo_url`: with three of them, Frappe shows its own logo on the login page, not ERPNext's.
app_home = "/desk/pak-compliance"
add_to_apps_screen = [
    {
        "name": app_name,
        "logo": "/assets/fbr_e_invoicing/images/pak-compliance-logo.svg",
        "title": app_title,
        "route": app_home,
        "setup_wizard_text": "Let's get your invoices accepted by FBR.",
        "has_permission": "fbr_e_invoicing.api.permissions.is_on_apps_screen",
        "sequence_id": 3,  # after ERPNext (1) and Frappe HR (2)
    }
]

# Plain files, so the app needs no build step. The version makes browsers fetch them anew: Frappe adds
# only the time of the last build to the address of the icons, and an update of the app needs no build.
app_include_css = f"/assets/fbr_e_invoicing/css/fbr_desk.css?v={app_version}"
app_include_icons = [f"/assets/fbr_e_invoicing/icons/module-icons.svg?v={app_version}"]

# ============================================================
# INSTALLATION
# ============================================================

after_install = "fbr_e_invoicing.install.after_install"
after_sync = "fbr_e_invoicing.install.after_sync"
after_migrate = "fbr_e_invoicing.install.after_migrate"
before_uninstall = "fbr_e_invoicing.install.before_uninstall"
before_tests = "fbr_e_invoicing.api.fbr_test_case.before_tests"

fixtures = [
    {"dt": "Custom HTML Block", "filters": [["name", "=", "FBR Setup Instructions Block"]]},
    {"dt": "Dashboard Chart", "filters": [["module", "=", "FBR E-Invoicing"]]},
    {"dt": "Number Card", "filters": [["module", "=", "FBR E-Invoicing"]]},
    {"dt": "Web Template", "filters": [["name", "=", "E-Invoice QR Code"]]},
]

# ============================================================
# DOCUMENTS
# ============================================================

doc_events = {
    "Company": {
        "validate": [
            "fbr_e_invoicing.api.fbr_setup.follow_mode",
            "fbr_e_invoicing.api.fbr_signature.validate_certificate",
            "fbr_e_invoicing.api.fbr_signature.validate_signature_image",
            "fbr_e_invoicing.api.fbr_withheld_sales_tax.set_accounts",
        ],
        # ERPNext creates the chart of accounts first.
        "on_update": [
            "fbr_e_invoicing.pakistan_tax_setup.on_company_update",
            "fbr_e_invoicing.api.fbr_deadlines.follow_settings",
        ],
    },
    "Customer": {
        "validate": [
            "fbr_e_invoicing.api.fbr_taxpayer.on_party_validate",
            "fbr_e_invoicing.api.fbr_withholding.set_group_of_party",
        ]
    },
    "Supplier": {
        "validate": [
            "fbr_e_invoicing.api.fbr_taxpayer.on_party_validate",
            "fbr_e_invoicing.api.fbr_withholding.set_group_of_party",
            "fbr_e_invoicing.api.fbr_withholding.warn_about_type",
        ]
    },
    "Item": {"before_validate": "fbr_e_invoicing.api.fbr_item.take_over_from_group"},
    "Purchase Invoice": {
        "before_validate": "fbr_e_invoicing.api.fbr_withholding.set_group",
        "validate": [
            "fbr_e_invoicing.api.fbr_purchase.check_supplier_invoice",
            "fbr_e_invoicing.api.fbr_withholding.warn_about_group",
            "fbr_e_invoicing.api.fbr_withheld_sales_tax.tell_about_withholding",
        ],
        "before_update_after_submit": "fbr_e_invoicing.api.fbr_purchase.check_supplier_invoice",
    },
    "Journal Entry": {"before_validate": "fbr_e_invoicing.api.fbr_withholding.set_group"},
    "Payment Entry": {
        "onload": "fbr_e_invoicing.api.fbr_advance.show_whether_fbr_is_used",
        "before_validate": "fbr_e_invoicing.api.fbr_withholding.set_group",
        "validate": "fbr_e_invoicing.api.fbr_withholding.warn_about_group",
        "on_submit": "fbr_e_invoicing.api.fbr_advance.remind_about_advance",
    },
    "Sales Invoice": {
        "onload": "fbr_e_invoicing.api.fbr_status.show_state",
        "before_insert": "fbr_e_invoicing.api.fbr_correction.reset_fbr_result",
        "before_validate": [
            "fbr_e_invoicing.api.fbr_correction.keep_fbr_result",
            "fbr_e_invoicing.api.fbr_validation.set_seller_province",
            "fbr_e_invoicing.api.fbr_validation.set_buyer_province",
            "fbr_e_invoicing.api.fbr_withholding.set_group",
            "fbr_e_invoicing.api.fbr_advance.apply_advances",
        ],
        "validate": [
            "fbr_e_invoicing.api.fbr_advance.validate_advances",
            "fbr_e_invoicing.api.fbr_validation.calculate_fbr_custom_taxes",
            "fbr_e_invoicing.api.fbr_validation.set_note_reason_for_pos",
            "fbr_e_invoicing.api.fbr_correction.validate_edited_invoice",
        ],
        "before_submit": [
            "fbr_e_invoicing.api.fbr_advance.warn_about_unused_advances",
            "fbr_e_invoicing.api.fbr_validation.validate_before_submit",
            "fbr_e_invoicing.api.fbr_validation.force_today_posting_date",
        ],
        "on_submit": "fbr_e_invoicing.api.fbr_submission.queue_on_submit",
        "before_update_after_submit": [
            "fbr_e_invoicing.api.fbr_correction.keep_fbr_result",
            "fbr_e_invoicing.api.fbr_validation.follow_submit_to_fbr",
            "fbr_e_invoicing.api.fbr_rejection.protect_reported_rows",
        ],
        "on_update_after_submit": "fbr_e_invoicing.api.fbr_submission.queue_when_ticked",
        "before_cancel": [
            "fbr_e_invoicing.api.fbr_correction.keep_fbr_result",
            "fbr_e_invoicing.api.fbr_correction.check_cancellation",
        ],
    },
    "POS Invoice": {
        "onload": "fbr_e_invoicing.api.fbr_status.show_state",
        "before_insert": "fbr_e_invoicing.api.fbr_correction.reset_fbr_result",
        "before_validate": [
            "fbr_e_invoicing.api.fbr_correction.keep_fbr_result",
            "fbr_e_invoicing.api.fbr_validation.set_seller_province",
            "fbr_e_invoicing.api.fbr_validation.set_buyer_province",
        ],
        "validate": [
            "fbr_e_invoicing.api.fbr_validation.calculate_fbr_custom_taxes",
            "fbr_e_invoicing.api.fbr_validation.set_note_reason_for_pos",
            "fbr_e_invoicing.api.fbr_correction.validate_edited_invoice",
        ],
        "before_submit": [
            "fbr_e_invoicing.api.fbr_validation.validate_before_submit",
            "fbr_e_invoicing.api.fbr_validation.force_today_posting_date",
        ],
        "on_submit": "fbr_e_invoicing.api.fbr_submission.queue_on_submit",
        "before_update_after_submit": [
            "fbr_e_invoicing.api.fbr_correction.keep_fbr_result",
            "fbr_e_invoicing.api.fbr_validation.follow_submit_to_fbr",
            "fbr_e_invoicing.api.fbr_rejection.protect_reported_rows",
        ],
        "on_update_after_submit": "fbr_e_invoicing.api.fbr_submission.queue_when_ticked",
        "before_cancel": [
            "fbr_e_invoicing.api.fbr_correction.keep_fbr_result",
            "fbr_e_invoicing.api.fbr_correction.check_cancellation",
        ],
    },
    "Stock Entry": {"on_submit": "fbr_e_invoicing.api.fbr_stock_transfer.remind_about_note"},
    "Transaction Deletion Record": {
        "before_submit": "fbr_e_invoicing.fbr_e_invoicing.doctype.fbr_logs.fbr_logs.protect_from_bulk_deletion",
    },
}

has_permission = {"File": "fbr_e_invoicing.api.permissions.may_open_file"}

# 3rd Schedule goods are taxed on their retail price.
extend_doctype_class = {
    doctype: ["fbr_e_invoicing.api.fbr_retail_price.TaxOnRetailPrice"]
    for doctype in ("Quotation", "Sales Order", "Delivery Note", "Sales Invoice", "POS Invoice")
}
extend_doctype_class["Sales Invoice"].append("fbr_e_invoicing.api.fbr_discount.DiscountBeforeAdvances")
extend_doctype_class["Purchase Invoice"] = ["fbr_e_invoicing.api.fbr_withheld_sales_tax.WithheldSalesTax"]
extend_doctype_class["File"] = ["fbr_e_invoicing.api.permissions.ProtectedFile"]
erpnext_taxable_base_resolvers = {
    "On Retail Price": "fbr_e_invoicing.api.fbr_retail_price.get_taxable_base",
}

# "Delete Transactions" of a Company removes everything that belongs to it, except for these.
# The test cases that FBR has accepted are needed after the test data is gone.
company_data_to_be_ignored = ["FBR Outlet", "FBR Scenario Test"]

doctype_js = {
    "Company": "public/js/company.js",
    "Customer": "public/js/customer.js",
    "Delivery Note": "public/js/delivery_note.js",
    "Item": "public/js/item.js",
    "Payment Entry": "public/js/payment_entry.js",
    "POS Invoice": "public/js/pos_invoice.js",
    "Purchase Invoice": "public/js/purchase_invoice.js",
    "Quotation": "public/js/quotation.js",
    "Sales Invoice": "public/js/sales_invoice.js",
    "Sales Order": "public/js/sales_order.js",
    "Sales Taxes and Charges Template": "public/js/sales_taxes_and_charges_template.js",
    "Stock Entry": "public/js/stock_entry.js",
    "Supplier": "public/js/supplier.js",
}

doctype_list_js = {
    "Customer": "public/js/customer_list.js",
    "POS Invoice": "public/js/pos_invoice_list.js",
    "Sales Invoice": "public/js/sales_invoice_list.js",
    "Supplier": "public/js/supplier_list.js",
}

# The Connections on their forms.
override_doctype_dashboards = {
    "Customer": "fbr_e_invoicing.api.fbr_connections.get_for_customer",
    "POS Invoice": "fbr_e_invoicing.api.fbr_connections.get_for_pos_invoice",
    "Purchase Invoice": "fbr_e_invoicing.api.fbr_connections.get_for_purchase_invoice",
    "Sales Invoice": "fbr_e_invoicing.api.fbr_connections.get_for_sales_invoice",
    "Stock Entry": "fbr_e_invoicing.api.fbr_connections.get_for_stock_entry",
    "Supplier": "fbr_e_invoicing.api.fbr_connections.get_for_supplier",
}

jinja = {
    "methods": [
        "fbr_e_invoicing.api.fbr_print.fbr_qr_code",
        "fbr_e_invoicing.api.fbr_print.get_fbr_debit_note",
        "fbr_e_invoicing.api.fbr_print.get_fbr_letterhead",
        "fbr_e_invoicing.api.fbr_print.get_fbr_print_data",
        "fbr_e_invoicing.api.fbr_print.get_fbr_sales_tax_certificate",
        "fbr_e_invoicing.api.fbr_print.get_fbr_software_declaration",
        "fbr_e_invoicing.api.fbr_print.get_fbr_stock_transfer_note",
        "fbr_e_invoicing.api.fbr_print.get_pak_print_data",
    ],
}

before_request = ["fbr_e_invoicing.api.fbr_print.wait_for_answer"]

# ============================================================
# BACKGROUND JOBS
# ============================================================

scheduler_events = {
    "cron": {
        "*/5 * * * *": ["fbr_e_invoicing.api.fbr_queue.process_due_items"],
        "*/15 * * * *": ["fbr_e_invoicing.api.fbr_incident.check_incidents"],
        "0 8 * * *": [
            "fbr_e_invoicing.api.fbr_alerts.send_daily_summary",
            "fbr_e_invoicing.api.fbr_deadlines.remind",
        ],
    },
    "daily_long": [
        "fbr_e_invoicing.api.fbr_closing.close_periods",
        "fbr_e_invoicing.api.fbr_taxpayer.check_due_taxpayers",
        "fbr_e_invoicing.api.fbr_deadlines.create_all_deadlines",
    ],
    "weekly_long": ["fbr_e_invoicing.master_data.sync_weekly"],
    "monthly_long": ["fbr_e_invoicing.pakistan_tax_setup.extend_withholding_rates"],
}
