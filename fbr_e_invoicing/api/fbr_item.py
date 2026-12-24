"""What new items get from their Item Group, so that nobody has to look up each HS Code again."""

import frappe

FIELDS = ("custom_hs_code", "custom_sale_type")


def take_over_from_group(doc, method=None):
    """`before_validate` of Item. What somebody has entered stays."""
    missing = [field for field in FIELDS if not doc.get(field)]
    if not missing or not doc.item_group or not (doc.is_new() or doc.has_value_changed("item_group")):
        return
    for group in _get_groups(doc.item_group):
        for field in missing:
            if group[field] and not doc.get(field):
                doc.set(field, group[field])


def _get_groups(name):
    """The group and those above it, the nearest first."""
    if not frappe.get_meta("Item Group").has_field(FIELDS[0]):
        # The app is newer than the last `migrate`. Items can be saved all the same.
        return []
    place = frappe.db.get_value("Item Group", name, ["lft", "rgt"], as_dict=True)
    if not place:
        return []
    return frappe.get_all(
        "Item Group",
        filters={"lft": ["<=", place.lft], "rgt": [">=", place.rgt]},
        fields=list(FIELDS),
        order_by="lft desc",
    )
