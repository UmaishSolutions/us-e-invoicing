"""What the Connections of ERPNext's own documents show of this app."""

from frappe import _


def _add(data, doctype, label, fieldname, type_field, items):
    data.setdefault("non_standard_fieldnames", {}).update(dict.fromkeys(items, fieldname))
    data.setdefault("dynamic_links", {})[fieldname] = [doctype, type_field]
    data.setdefault("transactions", []).append({"label": label, "items": items})
    return data


def _add_declaration(data):
    """The invoices are in a table of the declaration. Frappe looks for the field there as well."""
    data.setdefault("non_standard_fieldnames", {})["FBR Goods Declaration"] = "invoice"
    data.setdefault("transactions", []).append({"label": _("Customs"), "items": ["FBR Goods Declaration"]})
    return data


def get_for_sales_invoice(data):
    data = _add_declaration(data)
    return _add(data, "Sales Invoice", _("FBR"), "document_name", "document_type", ["FBR Logs", "FBR Queue"])


def get_for_purchase_invoice(data):
    return _add_declaration(data)


def get_for_pos_invoice(data):
    return _add(data, "POS Invoice", _("FBR"), "document_name", "document_type", ["FBR Logs", "FBR Queue"])


def get_for_stock_entry(data):
    # The field of the note has the name that ERPNext's own Connections expect.
    data.setdefault("transactions", []).append({"label": _("FBR"), "items": ["FBR Stock Transfer Note"]})
    return data


def get_for_customer(data):
    items = ["FBR Withholding Certificate", "FBR Tax Deposit"]
    return _add(data, "Customer", _("Withholding Tax"), "party", "party_type", items)


def get_for_supplier(data):
    items = ["FBR Withholding Certificate", "FBR Tax Deposit"]
    return _add(data, "Supplier", _("Withholding Tax"), "party", "party_type", items)
