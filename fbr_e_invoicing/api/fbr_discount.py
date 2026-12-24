"""A discount on an invoice that advance receipt invoices are taken off.

Frappe loads this file with every Sales Invoice, so it imports nothing else of this app.
"""

from frappe.utils import cint


class DiscountBeforeAdvances:
    """Extends Sales Invoice, see `extend_doctype_class` in hooks.py."""

    def calculate_taxes_and_totals(self):
        """A percentage off the grand total is meant for the whole supply. ERPNext would take it
        from what the advances have left, so with them it gets the amount found before."""
        percentage = self.get("additional_discount_percentage")
        if not percentage or not any(cint(tax.get("custom_fbr_advance_row")) for tax in self.taxes):
            return super().calculate_taxes_and_totals()
        self.additional_discount_percentage = 0
        try:
            super().calculate_taxes_and_totals()
        finally:
            self.additional_discount_percentage = percentage
