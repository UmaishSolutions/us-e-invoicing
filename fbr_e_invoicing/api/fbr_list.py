"""Reading a list of invoices that was downloaded from FBR's portal.

FBR describes neither the format nor the columns of these files, and changes its portal now and
then. So nothing here depends on them: the column with FBR Invoice Numbers is found by its content,
the others by their headings.
"""

import csv
import re
from collections import Counter
from datetime import UTC, datetime

import frappe
from bs4 import BeautifulSoup
from frappe import _
from frappe.utils import cstr, flt
from frappe.utils.data import convert_utc_to_system_timezone
from frappe.utils.xlsxutils import read_xls_file_from_attached_file, read_xlsx_file_from_attached_file

from fbr_e_invoicing.api.fbr_status import FBR_NUMBER

VALID, CANCELLED, EDITED = "Valid", "Cancelled", "Edited"
ENCODINGS = ("utf-8-sig", "utf-16", "cp1252")
# Headings, the best one first.
AMOUNT_HEADINGS = (
    r"incl.*tax|incl.*gst",
    r"grand total|(total|invoice|net) (invoice )?(amount|value)|^total$",
    r"^(?!.*\btax\b).*(amount|value)",
)
STATUS_HEADINGS = (r"^(invoice )?status$", r"status")
NOT_A_NAME = r"^(?!.*(ntn|cnic|reg|province|address|type))"
BUYER_HEADINGS = (rf"{NOT_A_NAME}.*(buyer|customer).*name", rf"{NOT_A_NAME}.*(buyer|customer)")
SELLER_HEADINGS = (rf"{NOT_A_NAME}.*(seller|supplier).*name", rf"{NOT_A_NAME}.*(seller|supplier)")


def read_list(content, amount_column="", status_column="", party_headings=BUYER_HEADINGS):
    """The invoices in a file: {columns, amount_column, status_column, invoices}.

    `invoices`: {FBR Invoice Number: {amounts, status, party, date}}. The same number can be on
    several rows, one for each item. The columns are only looked for if none is given.
    """
    rows = [[_clean(cell) for cell in row] for row in read_rows(content)]
    number_index = _find_numbers(rows)
    if number_index is None:
        frappe.throw(
            _(
                "There is no FBR Invoice Number in this file. It needs one row for each invoice or "
                "item, with a column that holds the numbers."
            ),
            title=_("Not a List of Invoices"),
        )
    first = next(index for index, row in enumerate(rows) if _get_number(row, number_index))
    columns = _name_columns(rows, first)
    data = [row for row in rows[first:] if _get_number(row, number_index)]
    amount_index = _choose(columns, amount_column, AMOUNT_HEADINGS, lambda index: _has_amounts(data, index))
    status_index = _choose(columns, status_column, STATUS_HEADINGS)
    party_index = _choose(columns, "", party_headings)

    invoices = {}
    for row in data:
        number = _get_number(row, number_index)
        invoice = invoices.setdefault(
            number, frappe._dict(number=number, amounts=[], status=VALID, party="", date=get_date(number))
        )
        if (amount := read_amount(_get(row, amount_index))) is not None:
            invoice.amounts.append(amount)
        invoice.status = _get_worst_status(invoice.status, read_status(_get(row, status_index)))
        invoice.party = invoice.party or cstr(_get(row, party_index)).strip()
    return frappe._dict(
        columns=[name for name in columns if name],
        amount_column=columns[amount_index] if amount_index is not None else "",
        status_column=columns[status_index] if status_index is not None else "",
        invoices=invoices,
    )


# ============================================================
# FILES
# ============================================================


def read_rows(content):
    """The rows of an Excel, CSV or HTML file. Portals like to call a web page an .xls file."""
    if content.startswith(b"PK\x03\x04"):
        return read_xlsx_file_from_attached_file(fcontent=content)
    if content.startswith(b"\xd0\xcf\x11\xe0"):
        return read_xls_file_from_attached_file(content)
    text = _decode(content)
    if text.lstrip().startswith("<"):
        return [
            [cell.get_text(" ", strip=True) for cell in row.find_all(["td", "th"])]
            for row in BeautifulSoup(text, "html.parser").find_all("tr")
        ]
    delimiter = max(",;\t|", key=text[:5000].count)
    return list(csv.reader(text.splitlines(), delimiter=delimiter))


def _decode(content):
    if not content.startswith((b"\xff\xfe", b"\xfe\xff")):
        # Almost every text can be read as UTF-16, but only as nonsense.
        encodings = [encoding for encoding in ENCODINGS if encoding != "utf-16"]
    else:
        encodings = ENCODINGS[1:]
    for encoding in encodings:
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    return content.decode("utf-8", errors="replace")


# ============================================================
# COLUMNS
# ============================================================


def _clean(cell):
    return cell.strip() if isinstance(cell, str) else cell


def _get(row, index):
    return row[index] if index is not None and index < len(row) else None


def _get_number(row, index):
    # Excel shows a leading apostrophe or tab for numbers that are kept as text.
    text = re.sub(r"[\s'\"=]", "", cstr(_get(row, index))).upper()
    return text if FBR_NUMBER.fullmatch(text) else ""


def _find_numbers(rows):
    found = Counter(index for row in rows for index in range(len(row)) if _get_number(row, index))
    return found.most_common(1)[0][0] if found else None


def _name_columns(rows, first):
    """The headings: the last row above the invoices that has more than one text."""
    width = max(len(row) for row in rows)
    heading = next((row for row in reversed(rows[:first]) if sum(bool(cstr(cell)) for cell in row) > 1), [])
    names, used = [], Counter()
    for index in range(width):
        name = re.sub(r"\s+", " ", cstr(_get(heading, index))).strip()
        if name:
            used[name] += 1
            if used[name] > 1:
                name = f"{name} ({used[name]})"
        names.append(name)
    return names


def _choose(columns, wanted, patterns, is_suitable=lambda index: True):
    if wanted in columns and wanted:
        return columns.index(wanted)
    for pattern in patterns:
        for index, name in enumerate(columns):
            if name and re.search(pattern, name.casefold()) and is_suitable(index):
                return index
    return None


def _has_amounts(data, index):
    return any(read_amount(_get(row, index)) is not None for row in data)


# ============================================================
# VALUES
# ============================================================


def read_amount(value):
    """A number, also with a currency and separators. None if there is none."""
    if isinstance(value, int | float):
        return flt(value)
    text = cstr(value).strip()
    match = re.search(r"-?\d[\d,]*(?:\.\d+)?", text)
    if not match:
        return None
    amount = flt(match.group().replace(",", ""))
    # Accountants write (1,000) for a negative amount.
    return -amount if text.startswith("(") and text.endswith(")") else amount


def read_status(value):
    """FBR's portal knows Valid, Edited, Cancelled and three kinds of partly corrected invoices."""
    text = cstr(value).casefold()
    if "partial" in text or "edit" in text:
        return EDITED
    return CANCELLED if "cancel" in text else VALID


def _get_worst_status(first, second):
    return max(first, second, key=(VALID, EDITED, CANCELLED).index)


def get_date(number):
    """When FBR gave the number out, in the time of this site: its last 13 digits are milliseconds."""
    time = datetime.fromtimestamp(int(number[-13:]) / 1000, tz=UTC).replace(tzinfo=None)
    return convert_utc_to_system_timezone(time).replace(tzinfo=None)
