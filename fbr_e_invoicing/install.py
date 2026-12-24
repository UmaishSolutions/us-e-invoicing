import click
import frappe
from frappe import _

from fbr_e_invoicing.api.fbr_print_formats import withdraw_print_formats
from fbr_e_invoicing.api.fbr_retail_price import offer_charge_type, withdraw_charge_type
from fbr_e_invoicing.master_data import create_fixed_lists
from fbr_e_invoicing.pakistan_tax_setup import extend_withholding_rates, set_up_new_companies


def after_install():
    create_fixed_lists()


def after_sync():
    """Once the custom fields exist."""
    offer_charge_type()
    set_up_new_companies()


def after_migrate():
    """Add what is missing. Nothing that exists is changed."""
    create_fixed_lists()
    offer_charge_type()
    set_up_new_companies()
    extend_withholding_rates()


def before_uninstall():
    """Say what is lost with the app, and remove what Frappe would leave behind."""
    if accepted := frappe.db.count("FBR Logs", {"status": "Success", "sandbox": 0}):
        click.secho(
            _(
                "FBR Logs has the records of accepted invoices ({0}). They have to be kept for six years, "
                "but are deleted with this app. Keep a backup of this site and its encryption_key."
            ).format(accepted),
            fg="yellow",
        )
    for doctype, filters in (
        ("Scheduled Job Type", {"method": ["like", "fbr_e_invoicing.%"]}),
        ("Custom HTML Block", {"name": "FBR Setup Instructions Block"}),
    ):
        for name in frappe.get_all(doctype, filters=filters, pluck="name"):
            frappe.delete_doc(doctype, name, force=True, ignore_permissions=True)
    withdraw_charge_type()
    withdraw_print_formats()
