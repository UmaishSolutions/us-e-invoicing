"""FBR's error codes, and where in ERPNext the cause is usually found.

The codes are those of "Sales Error Codes" in FBR's Technical Specification for the DI API,
version 1.12. FBR's own words are always shown as well: the hint only adds where to look.
"""

import json

from frappe import _
from frappe.utils import cint, cstr


def _hints():
    company = _("Check the Tax ID of the Company.")
    buyer = _("Check the Tax ID, NTN or CNIC of the customer: 7 digits for an NTN, 13 for a CNIC.")
    hs_code = _(
        "Correct the HS Code on the Tax tab of the item, then use FBR > Correct Rejected Invoices "
        "there. To correct only this invoice, change it in the row."
    )
    sale_type = _(
        "Correct the Sale Type on the Tax tab of the item, then use FBR > Correct Rejected Invoices "
        "there. To correct only this invoice, change it in the row."
    )
    rate = _("Check the rate in the Item Tax Template, or the FBR Rate on the item.")
    calculation = _(
        "Sales tax is not the rate times the value of the item. Check the Item Tax Template and "
        "the taxes table of the invoice."
    )
    original = _("Choose the original invoice in Return Against. It needs an FBR Invoice Number.")
    exceeds_original = _("A note cannot change more than the original invoice contains.")
    retail_price = _(
        "The tax is calculated from the FBR Retail Price. Correct it on the item, then cancel the "
        "invoice, amend it and correct the price in its row as well."
    )
    uom = _("FBR accepts only certain units for an HS Code. They are listed on the HS Code.")
    date = _("Check the posting date of the invoice.")
    note_reason = _("FBR's interface has no field for the reason of a note. Ask PRAL how to send it.")
    return {
        "0001": company,
        "0002": buyer,
        "0003": _("Tax invoices are Sale Invoices or Debit Notes for FBR. Check Returns on the Company."),
        "0005": date,
        "0009": buyer,
        "0010": _("Enter the name of the customer."),
        "0012": _("Choose the FBR Registration on the customer."),
        "0013": sale_type,
        "0018": _("Add the sales tax to the taxes table of the invoice."),
        "0019": hs_code,
        "0020": rate,
        "0021": _("Every item needs a quantity and a value."),
        "0023": _("Add the sales tax to the taxes table of the invoice."),
        "0026": original,
        "0027": note_reason,
        "0028": note_reason,
        "0029": _("A note cannot be dated before the original invoice."),
        "0031": _("Add the sales tax to the taxes table of the invoice."),
        "0034": _("FBR accepts notes for 180 days after the original invoice."),
        "0035": _("A note cannot be dated before the original invoice."),
        "0036": exceeds_original,
        "0037": exceeds_original,
        "0042": date,
        "0043": date,
        "0044": hs_code,
        "0046": rate,
        "0052": _(
            "FBR does not allow this HS Code with this Sale Type. Correct them on the Tax tab of the "
            "item, then use FBR > Correct Rejected Invoices there. To correct only this invoice, "
            "change them in the row."
        ),
        "0053": _("Choose the FBR Registration on the customer."),
        "0057": original,
        "0058": _("The customer has the same tax number as the Company."),
        "0064": _("FBR already has a note for the original invoice."),
        "0067": exceeds_original,
        "0068": exceeds_original,
        "0071": _("FBR lets only some taxpayers add notes. Ask PRAL whether your registration may."),
        "0073": _("Choose the Province of the Company."),
        "0074": _("Choose the Province of the customer."),
        "0077": _("Enter the SRO / Schedule No on the item. FBR > Rate and SRO looks it up."),
        "0078": _("Enter the SRO Item Serial No on the item. FBR > Rate and SRO looks it up."),
        "0079": _("FBR does not allow the 5% rate for a value above 20,000."),
        "0080": _("Add Further Tax to the taxes table of the invoice."),
        "0082": company,
        "0083": company,
        "0088": _("FBR allows only letters, digits and hyphens in invoice numbers."),
        "0089": _("Add the excise duty to the taxes table of the invoice."),
        "0090": retail_price,
        "0091": _("Extra Tax is not allowed for this Sale Type. Remove it from the taxes table."),
        "0092": sale_type,
        "0093": _("FBR does not allow manufacturers to use this Sale Type."),
        "0095": _("Add Extra Tax to the taxes table of the invoice."),
        "0096": uom,
        "0097": uom,
        "0098": _("Every item needs a quantity and a value."),
        "0099": uom,
        "0100": _("Cotton ginners may invoice registered buyers only."),
        "0101": _("Steel is invoiced with the Sale Type for toll manufacturing."),
        "0102": retail_price,
        "0103": calculation,
        "0104": calculation,
        "0105": calculation,
        "0106": buyer,
        "0107": buyer,
        "0108": company,
        "0113": date,
        "0300": _("An amount or a quantity is missing, zero, negative or has too many decimals."),
        "0401": _("The token does not belong to the seller. Check the Tax ID and the token of the Company."),
        "0402": buyer,
    }


def get_messages(response):
    """What FBR said about an invoice, as a list of {item, code, text, hint}.

    `item` is the row of the invoice, or 0 for the invoice as a whole.
    """
    if isinstance(response, str):
        try:
            response = json.loads(response)
        except ValueError:
            return []
    validation = response.get("validationResponse") if isinstance(response, dict) else None
    if not isinstance(validation, dict):
        return []

    hints = _hints()
    messages = []

    def add(item, code, text):
        code, text = cstr(code).strip(), cstr(text).strip()
        if text and not any(m["item"] == item and m["text"] == text for m in messages):
            messages.append({"item": item, "code": code, "text": text, "hint": hints.get(code, "")})

    add(0, validation.get("errorCode"), validation.get("error"))
    for row in validation.get("invoiceStatuses") or []:
        if isinstance(row, dict):
            number = cint(row.get("rowInERPNext") or row.get("itemSNo"))
            add(number, row.get("errorCode"), row.get("error"))
    return messages


def as_text(messages):
    """The same as one line per message, for notifications and lists."""
    lines = []
    for message in messages:
        text = message["text"]
        if message["item"]:
            text = _("Row {0}: {1}").format(message["item"], text)
        if message["code"]:
            text = f"{text} ({message['code']})"
        lines.append(text)
    return "\n".join(lines)
