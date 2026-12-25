"""What decides how a supply is taxed: the schedules of the Sales Tax Act, SROs, the services of Islamabad
Capital Territory and excise law. Each provision has the Sale Type and the words that FBR wants on an invoice.

They come with the app, in `data/provisions.json`: in short words, with the address of the text of the law.
Every update of the app renews them. What people have added themselves stays, and so does the tick at those
that they do not want to see.
"""

import re
from collections import Counter, defaultdict

import frappe
from frappe.utils import cstr, getdate, now_datetime, nowdate
from frappe.utils.caching import request_cache

from fbr_e_invoicing.api.fbr_reference import parse_rate
from fbr_e_invoicing.utils import read_data

PROVISION = "FBR Provision"
FIELDS = (
    "schedule",
    "serial_no",
    "about",
    "rate",
    "applies_to",
    "valid_from",
    "valid_until",
    "description",
    "conditions",
    "hs_codes",
    "likely_hs_codes",
    "sale_type",
    "fbr_rate",
    "sro_schedule_no",
    "law",
    "source",
    "position",
)
RATE, EXCISE_DUTY, FURTHER_TAX = "Rate", "Federal Excise Duty", "Further Tax"
SUPPLIES_AND_IMPORTS, IMPORTS = "Supplies and Imports", "Imports"

# How a provision was found: the law names the HS Code, such goods usually have it, or the words are the same.
# The standard rate is what applies otherwise.
BY_LAW, USUAL, BY_WORDS, OTHERWISE = "law", "usual", "words", "otherwise"
STANDARD_RATE = "Section 3(1)"
MOST_BY_WORDS = 12
# What fits much less than the best one is left out.
LEAST_SHARE = 0.25

# Chapter, heading, subheading, and the code of FBR's list
CODE_LENGTHS = (8, 6, 4, 2)
WITHOUT_MEANING = {
    "all", "and", "any", "are", "but", "for", "from", "goods", "has", "have", "including", "into", "item",
    "made", "not", "other", "pakistan", "per", "such", "than", "that", "the", "their", "this", "which",
    "who", "whose", "with", "without",
}  # fmt: skip

NUMBERS = {
    word: str(number)
    for number, word in enumerate(
        (
            "first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth",
            "eleventh", "twelfth", "thirteenth",
        ),
        1,
    )
} | {"i": "1", "ii": "2", "iii": "3", "iv": "4"}  # fmt: skip
# FBR writes "8th Schedule Table I" and "EIGHTH SCHEDULE Table 1", "6th Schd Table I" and "6th Schedule Table I"
NOISE = {"sro", "schedule", "schd", "sch", "no", "st", "nd", "rd", "th", "the", "of"}


# ============================================================
# THE PROVISIONS OF THE APP
# ============================================================


def get_name(schedule, serial_no):
    """What a provision is called: "8th Schedule Table I, 56", "Section 3(1A)" or "SRO 1735(I)/2024"."""
    schedule, serial_no = cstr(schedule).strip(), cstr(serial_no).strip()
    if not serial_no:
        return schedule
    return f"{schedule} {serial_no}" if schedule == "Section" else f"{schedule}, {serial_no}"


def read_provisions():
    """{name: values} of what comes with the app"""
    provisions, defaults = {}, {"about": RATE, "applies_to": SUPPLIES_AND_IMPORTS}
    for schedule in read_data("provisions")["schedules"]:
        for row in schedule["rows"]:
            # What a row says itself goes before what its schedule says.
            values = {**defaults, **schedule, **row, "serial_no": row.get("serial"), "position": 0}
            values["position"] = len(provisions) + 1
            name = get_name(values["schedule"], values["serial_no"])
            provisions[name] = {field: values.get(field) or None for field in FIELDS}
    return provisions


def update_provisions():
    """`after_install` and `after_migrate`: bring what comes with the app up to date."""
    shipped = read_provisions()
    existing = {
        row.name: row for row in frappe.get_all(PROVISION, fields=["name", "shipped", *FIELDS], limit=0)
    }
    now, user = now_datetime(), frappe.session.user
    frappe.db.bulk_insert(
        PROVISION,
        ["name", "shipped", "creation", "modified", "owner", "modified_by", *FIELDS],
        [
            (name, 1, now, now, user, user, *values.values())
            for name, values in shipped.items()
            if name not in existing
        ],
        ignore_duplicates=True,
    )
    for name, row in existing.items():
        if not row.shipped:
            # Added here. It stays, even if the app has one with this name by now.
            continue
        if name not in shipped:
            frappe.db.delete(PROVISION, {"name": name})
        elif any(cstr(row[field]) != cstr(shipped[name][field]) for field in FIELDS):
            frappe.db.set_value(PROVISION, name, shipped[name])


# ============================================================
# FINDING THEM
# ============================================================


def get_provisions(**filters):
    """Those that are not switched off, in the order of the law"""
    return frappe.get_all(
        PROVISION,
        filters={"disabled": 0, **filters},
        fields=["name", *FIELDS],
        order_by="position asc, name asc",
        limit=0,
    )


def is_in_force(provision, date=None):
    date = getdate(date or nowdate())
    return not (
        (provision.valid_from and getdate(provision.valid_from) > date)
        or (provision.valid_until and getdate(provision.valid_until) < date)
    )


def split_codes(text):
    """The digits of each HS Code in a text such as "31, 87.03, 8703.2323" """
    return [code for part in re.split(r"[,;\s]+", cstr(text)) if (code := re.sub(r"\D", "", part))]


class ProvisionIndex:
    """Finds the provisions for goods. Made once for many items."""

    def __init__(self, provisions):
        self.provisions = provisions
        self.by_code = defaultdict(list)
        for provision in provisions:
            for fieldname, found in (("hs_codes", BY_LAW), ("likely_hs_codes", USUAL)):
                for code in split_codes(provision[fieldname]):
                    self.by_code[code].append((provision, found))

    def find_by_code(self, hs_code):
        """[(provision, how it was found)]: first those whose code says the most about the goods"""
        digits, matches = re.sub(r"\D", "", cstr(hs_code)), {}
        for found in (BY_LAW, USUAL):
            for length in CODE_LENGTHS:
                if len(digits) < length:
                    continue
                for provision, how in self.by_code.get(digits[:length], ()):
                    if how == found:
                        matches.setdefault(provision.name, (provision, how))
        return list(matches.values())

    def find_by_words(self, text, least_words=1):
        """The provisions with the same words. A rare word counts more than one that is everywhere."""
        wanted = get_words(text)
        if not wanted:
            return []
        words = {row.name: get_words(f"{row.schedule} {row.description}") for row in self.provisions}
        frequency = Counter(word for found in words.values() for word in found)
        least_words, scores = min(least_words, len(wanted)), {}
        for row in self.provisions:
            common = wanted & words[row.name]
            scores[row.name] = (
                sum(1 / frequency[word] for word in common) if len(common) >= least_words else 0
            )
        least = LEAST_SHARE * max(scores.values(), default=0)
        rows = [row for row in self.provisions if scores[row.name] and scores[row.name] >= least]
        rows.sort(key=lambda row: -scores[row.name])
        return [(row, BY_WORDS) for row in rows[:MOST_BY_WORDS]]


def get_words(text):
    """What a text is about, in the singular"""
    words = re.findall(r"[a-z]{3,}", cstr(text).casefold())
    return {_get_singular(word) for word in words if word not in WITHOUT_MEANING}


def _get_singular(word):
    for ending, replacement in (("ies", "y"), ("sses", "ss"), ("xes", "x"), ("ches", "ch"), ("shes", "sh")):
        if word.endswith(ending) and len(word) > len(ending) + 2:
            return word[: -len(ending)] + replacement
    return word[:-1] if word.endswith("s") and not word.endswith("ss") and len(word) > 3 else word


@request_cache
def _get_goods_without_further_tax():
    rows = get_provisions(about=FURTHER_TAX)
    return ProvisionIndex([row for row in rows if is_in_force(row) and not parse_rate(row.rate)])


def is_free_of_further_tax(hs_code):
    """Whether SRO 648(I)/2013 names such goods. What it says about buyers and sellers has no HS Code."""
    return bool(_get_goods_without_further_tax().find_by_code(hs_code))


@frappe.whitelist()
def find_provisions(hs_code: str | None = None, text: str | None = None):
    """What the law says today about goods with this HS Code, or about these words"""
    frappe.has_permission(PROVISION, "read", throw=True)
    provisions = [row for row in get_provisions() if is_in_force(row)]
    index = ProvisionIndex([row for row in provisions if row.name != STANDARD_RATE])
    found = index.find_by_code(hs_code)
    names = {provision.name for provision, _how in found}
    # Where the HS Code already says something, one word is not enough: face cream is no ice cream.
    similar = index.find_by_words(text, least_words=2 if found else 1)
    more = [match for match in similar if match[0].name not in names]
    # What only concerns imports, or something else than the rate, comes after the others.
    found.sort(key=lambda match: (match[1] != BY_LAW, match[0].about != RATE, match[0].applies_to == IMPORTS))
    otherwise = [(row, OTHERWISE) for row in provisions if row.name == STANDARD_RATE]
    return [{**provision, "found": how} for provision, how in [*found, *more, *otherwise]]


@frappe.whitelist()
def describe_sale_type(
    sale_type: str | None = None, schedule_no: str | None = None, serial_no: str | None = None
):
    """For the help on a form: what a sale type is for, and what the SRO that belongs to it says"""
    frappe.has_permission(PROVISION, "read", throw=True)
    fields = ["description", "buyer", "rate", "what_to_fill_in", "law", "input_tax"]
    provision = get_finder().find(schedule_no, serial_no)
    return {
        "sale_type": sale_type and frappe.db.get_value("FBR Sale Type", sale_type, fields, as_dict=True),
        "provision": provision and {**provision, "in_force": is_in_force(provision)},
    }


# ============================================================
# WHAT AN ITEM OR AN INVOICE REFERS TO
# ============================================================


def get_schedule_key(text):
    """The same for all ways to write a schedule or an SRO"""
    parts = re.findall(r"[a-z]+|\d+", cstr(text).casefold().replace("|", "i"))
    return " ".join(NUMBERS.get(part, part) for part in parts if part not in NOISE)


def get_serial_key(text):
    return " ".join(re.findall(r"[a-z]+|\d+", cstr(text).casefold()))


class ProvisionFinder:
    """Finds the provision that somebody has entered as SRO and serial number. Also one that has ended:
    whoever still refers to it has to know."""

    def __init__(self, provisions):
        self.by_name, self.by_name_at_fbr = {}, defaultdict(list)
        for row in provisions:
            serial = get_serial_key(row.serial_no)
            self.by_name.setdefault((get_schedule_key(row.schedule), serial), row)
            if row.sro_schedule_no:
                self.by_name_at_fbr[get_schedule_key(row.sro_schedule_no), serial].append(row)

    def find(self, schedule_no, serial_no):
        key = get_schedule_key(schedule_no), get_serial_key(serial_no)
        if not key[0]:
            return None
        if key in self.by_name:
            return self.by_name[key]
        # FBR has one name for all tables of a schedule of excise law. Then it is not clear which is meant.
        found = self.by_name_at_fbr.get(key, ())
        return found[0] if len(found) == 1 else None


@request_cache
def get_finder():
    return ProvisionFinder(get_provisions())
