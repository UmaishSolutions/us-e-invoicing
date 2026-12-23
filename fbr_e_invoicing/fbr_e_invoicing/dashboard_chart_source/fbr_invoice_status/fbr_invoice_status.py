# Copyright (c) 2027, Umaish Solutions and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.utils import formatdate

from fbr_e_invoicing.api.fbr_dashboard import get_card_company, get_trend


@frappe.whitelist()
def get(
    chart_name: str | None = None,
    chart: dict | str | None = None,
    no_cache: bool | int | str | None = None,
    filters: list | dict | str | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
    timespan: str | None = None,
    time_interval: str | None = None,
    heatmap_year: int | str | None = None,
):
    """Invoices of the last days: accepted by FBR, and still missing there."""
    company = get_card_company()
    trend = get_trend(company) if company else {"dates": [], "accepted": [], "missing": []}
    return {
        "labels": [formatdate(date, "d MMM") for date in trend["dates"]],
        "datasets": [
            {"name": _("Accepted"), "values": trend["accepted"]},
            {"name": _("Not at FBR"), "values": trend["missing"]},
        ],
    }
