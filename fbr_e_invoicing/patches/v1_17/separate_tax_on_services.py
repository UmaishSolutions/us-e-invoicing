import frappe

from fbr_e_invoicing.api.fbr_tax import SALES_TAX, SERVICE_TAX, is_provincial


def execute():
    """`FBR Tax Type` has a value of its own for the sales tax of the provinces. Until now, Sales Tax was
    chosen for it, and the name of the account told the two apart. Now the choice alone decides."""
    for account in frappe.get_all(
        "Account", filters={"custom_fbr_tax_type": SALES_TAX}, fields=["name", "account_name"]
    ):
        if is_provincial(account.account_name):
            frappe.db.set_value("Account", account.name, "custom_fbr_tax_type", SERVICE_TAX)
