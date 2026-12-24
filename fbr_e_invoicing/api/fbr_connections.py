"""What the Connections of ERPNext's own documents show of this app."""

from frappe import _


def _add(data, doctype, label, fieldname, type_field, items):
    data.setdefault("non_standard_fieldnames", {}).update(dict.fromkeys(items, fieldname))
    data.setdefault("dynamic_links", {})[fieldname] = [doctype, type_field]
    data.setdefault("transactions", []).append({"label": label, "items": items})
    return data


def get_for_sales_invoice(data):
    return _add(data, "Sales Invoice", _("FBR"), "document_name", "document_type", ["FBR Logs", "FBR Queue"])


def get_for_pos_invoice(data):
    return _add(data, "POS Invoice", _("FBR"), "document_name", "document_type", ["FBR Logs", "FBR Queue"])


def get_for_customer(data):
    items = ["FBR Withholding Certificate", "FBR Tax Deposit"]
    return _add(data, "Customer", _("Withholding Tax"), "party", "party_type", items)


def get_for_supplier(data):
    items = ["FBR Withholding Certificate", "FBR Tax Deposit"]
    return _add(data, "Supplier", _("Withholding Tax"), "party", "party_type", items)
