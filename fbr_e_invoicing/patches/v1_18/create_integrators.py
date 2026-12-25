from urllib.parse import urlparse

import frappe
from frappe.utils import cstr

from fbr_e_invoicing.patches.v1_18.rename_api_endpoint import FIELD
from fbr_e_invoicing.utils import FBR_ENDPOINTS, FBR_GATEWAY, INTEGRATOR


def execute():
    """An address that somebody has entered on a Company becomes a record of its own. Invoices and
    questions go where they went before."""
    if not frappe.db.has_column("Company", FIELD):
        return
    # The field itself is only added at the end of the update, so Frappe does not know it yet.
    company = frappe.qb.DocType("Company")
    rows = (
        frappe.qb.from_(company)
        .select(company.name, company.custom_fbr_mode, company[FIELD])
        .where(company[FIELD] != "")
        .run()
    )
    for name, mode, value in rows:
        if frappe.db.exists(INTEGRATOR, value):
            continue
        integrator = _get_integrator(value.strip().rstrip("/"), cstr(mode).casefold())
        frappe.qb.update(company).set(company[FIELD], integrator).where(company.name == name).run()
    frappe.clear_cache(doctype="Company")


def _get_integrator(url, mode):
    """The name of the record for this address, or None if it is what the Mode stands for anyway."""
    if not url or url == FBR_ENDPOINTS.get(mode):
        return None
    # The address of the other Mode. Nothing was sent then, and that stays so.
    is_blocked = url in FBR_ENDPOINTS.values()
    if is_blocked:
        mode = next(key for key, address in FBR_ENDPOINTS.items() if address == url)
    kind = "production" if mode == "production" else "sandbox"
    check_url = url.replace("postinvoicedata", "validateinvoicedata")
    values = {
        f"{kind}_url": url,
        f"{kind}_check_url": check_url if check_url != url else "",
        "lookup_url": FBR_GATEWAY,
    }
    host = urlparse(url).hostname or url
    for name in (host, *(f"{host} {number}" for number in range(2, 100))):
        if not frappe.db.exists(INTEGRATOR, name):
            doc = frappe.new_doc(INTEGRATOR, integrator_name=name, name=name, **values)
            # Whatever the address looks like, it has worked until now.
            doc.db_insert()
            return name
        if is_blocked:
            continue
        known = frappe.db.get_value(INTEGRATOR, name, [f"{kind}_url", "lookup_url"], as_dict=True)
        if known[f"{kind}_url"] in (url, None, "") and known.lookup_url == FBR_GATEWAY:
            frappe.db.set_value(INTEGRATOR, name, values)
            return name
