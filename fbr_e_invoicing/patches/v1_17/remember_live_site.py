from fbr_e_invoicing.api.fbr_setup import remember_site
from fbr_e_invoicing.utils import get_enabled_companies, is_production


def execute():
    """Whoever reports real invoices does so from here. A copy on another site is told apart by it."""
    if any(is_production(company) for company in get_enabled_companies()):
        remember_site()
