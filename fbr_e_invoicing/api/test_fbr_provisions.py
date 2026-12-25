import re
from unittest.mock import patch

import frappe
from frappe.utils import add_days, cstr, nowdate, random_string

from fbr_e_invoicing.api import fbr_provisions
from fbr_e_invoicing.api.fbr_provisions import (
    BY_LAW,
    BY_WORDS,
    FIELDS,
    OTHERWISE,
    PROVISION,
    STANDARD_RATE,
    USUAL,
    ProvisionFinder,
    describe_sale_type,
    find_provisions,
    get_provisions,
    read_provisions,
    update_provisions,
)
from fbr_e_invoicing.api.fbr_test_case import FBRTestCase
from fbr_e_invoicing.utils import read_data


class TestProvisions(FBRTestCase):
    def provision(self, **values):
        values = {"schedule": f"SRO {random_string(5)}", "serial_no": "1", "description": "Goods", **values}
        return frappe.get_doc(doctype=PROVISION, **values).insert()

    def find(self, *args):
        return {row["name"]: row["found"] for row in find_provisions(*args)}

    # ------------------------------------------------------- what comes with the app

    def test_library_is_complete(self):
        shipped = read_provisions()
        self.assertEqual(
            {row.name for row in frappe.get_all(PROVISION, filters={"shipped": 1}, limit=0)}, set(shipped)
        )
        meta, sale_types = frappe.get_meta(PROVISION), {row["name"] for row in read_data("sale_types")}
        for name, values in shipped.items():
            doc = frappe.get_doc(doctype=PROVISION, **values)
            for field in ("hs_codes", "likely_hs_codes"):
                self.assertEqual(doc.get_codes(field), values[field], name)
            for field in ("about", "applies_to"):
                self.assertIn(values[field], meta.get_field(field).options.split("\n"), name)
            self.assertIn(values["sale_type"], {None, *sale_types}, name)
            self.assertRegex(values["source"], r"^https://\S+$", name)
            self.assertTrue(values["description"] and values["law"], name)
            for field in FIELDS:
                self.assertFalse(
                    re.search(r"\s{2}|^\s|\s$| ,", cstr(values[field])), (name, field, values[field])
                )

    def test_update_leaves_the_rest_alone(self):
        own = self.provision(disabled=1)
        first, second, third = list(read_provisions())[:3]
        frappe.db.set_value(PROVISION, first, {"description": "Old", "disabled": 1})
        frappe.db.delete(PROVISION, {"name": second})
        gone = self.provision()
        frappe.db.set_value(PROVISION, gone.name, "shipped", 1)
        # One that somebody had before the app had it
        frappe.db.set_value(PROVISION, third, {"description": "Mine", "shipped": 0})
        update_provisions()
        self.assertNotEqual(frappe.db.get_value(PROVISION, first, "description"), "Old")
        self.assertTrue(frappe.db.get_value(PROVISION, first, "disabled"))
        self.assertTrue(frappe.db.exists(PROVISION, second))
        self.assertFalse(frappe.db.exists(PROVISION, gone.name))
        self.assertEqual(frappe.db.get_value(PROVISION, third, "description"), "Mine")
        self.assertTrue(frappe.db.exists(PROVISION, own.name))
        with patch.object(frappe.db, "set_value") as write:
            update_provisions()
        write.assert_not_called()

    def test_what_comes_with_the_app_stays_as_it_is(self):
        doc = frappe.get_doc(PROVISION, {"shipped": 1})
        doc.disabled = 1
        doc.save()
        doc.rate = "3%"
        self.assertRaisesRegex(frappe.ValidationError, "renews it with each update", doc.save)
        self.assertRaisesRegex(frappe.ValidationError, "add it again", doc.reload().delete)
        copy = self.provision(schedule=doc.schedule, serial_no=doc.serial_no, shipped=1)
        self.assertEqual((copy.name, copy.shipped), (f"{doc.name}-1", 0))
        copy.delete()

    def test_hs_codes_in_one_form(self):
        doc = self.provision(hs_codes="31 8703,87032323;  0102.2930", valid_from=nowdate())
        self.assertEqual(doc.hs_codes, "31, 87.03, 8703.2323, 0102.2930")
        doc.hs_codes = "31, 870"
        self.assertRaisesRegex(frappe.ValidationError, "870</strong> is not an HS Code|870</b>", doc.save)
        doc.reload().update({"hs_codes": "", "valid_until": add_days(nowdate(), -1)})
        self.assertRaisesRegex(frappe.ValidationError, "before Valid From", doc.save)

    # ------------------------------------------------------- finding them

    def test_found_by_hs_code(self):
        code, chapter, heading = (
            self.provision(hs_codes=codes).name for codes in ("9899.0101", "98", "98.99")
        )
        usual = self.provision(likely_hs_codes="9899.0101").name
        self.provision(hs_codes="9899.0102")
        found = [name for name in self.find("9899.0101") if name in (code, chapter, heading, usual)]
        self.assertEqual(found, [code, heading, chapter, usual])
        self.assertEqual(self.find("9899.0101")[usual], USUAL)
        self.assertEqual(self.find("9899.0101")[code], BY_LAW)
        # What applies to goods that nothing names is always the last one.
        self.assertEqual(self.find("", ""), {STANDARD_RATE: OTHERWISE})
        self.assertEqual(list(self.find("9899.0101"))[-1], STANDARD_RATE)

    def test_only_what_applies_today(self):
        today = nowdate()
        ended = self.provision(hs_codes="9899.0103", valid_until=add_days(today, -1)).name
        coming = self.provision(hs_codes="9899.0103", valid_from=add_days(today, 1)).name
        switched_off = self.provision(hs_codes="9899.0103", disabled=1).name
        current = self.provision(hs_codes="9899.0103", valid_from=today, valid_until=today).name
        self.assertEqual(
            {ended, coming, switched_off, current} & set(self.find("9899.0103")),
            {current},
        )

    def test_found_by_words(self):
        match = self.provision(description="Zorblaxes for dentists").name
        self.provision(description="Chairs for dentists")
        self.assertEqual(next(iter(self.find(None, "the zorblax of a dentist"))), match)
        self.assertEqual(self.find(None, "Zorblax")[match], BY_WORDS)
        self.assertEqual(self.find(None, "the for and"), {STANDARD_RATE: OTHERWISE})

    def test_one_word_is_not_enough_where_the_code_is_known(self):
        by_code = self.provision(hs_codes="9899.0104", description="Goods for the face").name
        one_word = self.provision(description="Zorblax cream").name
        both_words = self.provision(description="Cream for a quombled face").name
        found = self.find("9899.0104", "quombled cream")
        self.assertEqual((found[by_code], found[both_words]), (BY_LAW, BY_WORDS))
        self.assertNotIn(one_word, found)
        self.assertIn(one_word, self.find(None, "zorblax"))
        self.assertIn(one_word, self.find("9899.0104", "zorblax"))

    def test_well_known_goods(self):
        for hs_code, text, name in (
            ("8517.1300", None, "9th Schedule, 1(A)"),
            ("8703.2323", None, "SRO 297(I)/2023 Table I, 3"),
            (None, "tractors", "8th Schedule Table I, 86"),
            (None, "cement in bags", "3rd Schedule, 33"),
            (None, "software development", "ICTO Table I, 11"),
        ):
            self.assertIn(name, self.find(hs_code, text))

    def test_fbrs_ways_to_write_them(self):
        """PRAL's examples and FBR's lists spell the same schedule in different ways."""
        finder = ProvisionFinder(get_provisions())
        for schedule, serial, name in (
            ("EIGHTH SCHEDULE Table 1", "82", "8th Schedule Table I, 82"),
            ("8th Schedule Table I", "56", "8th Schedule Table I, 56"),
            ("6th Schd Table I", "100", "6th Schedule Table I, 100"),
            ("6th Schd Table III", "20", "6th Schedule Table III, 20"),
            ("NINTH SCHEDULE", "1(A)", "9th Schedule, 1(A)"),
            ("ICTO TABLE I", "1(ii)(ii)(a)", "ICTO Table I, 1(ii)(ii)(a)"),
            ("297(I)/2023-Table-I", "12", "SRO 297(I)/2023 Table I, 12"),
            ("SRO 297(|)/2023 Table I", " 12 ", "SRO 297(I)/2023 Table I, 12"),
            ("581(1)/2024", "Region-I", "SRO 581(I)/2024, Region-I"),
        ):
            found = finder.find(schedule, serial)
            self.assertEqual(found and found.name, name, (schedule, serial))
        for schedule, serial in (("", ""), ("8th Schedule Table I", "999"), (None, None)):
            self.assertIsNone(finder.find(schedule, serial))

    def test_help_on_a_form(self):
        help_text = describe_sale_type("Potassium Chlorate", "EIGHTH SCHEDULE Table 1", "56")
        self.assertIn("Match makers", help_text["sale_type"]["description"])
        self.assertEqual(help_text["provision"]["name"], "8th Schedule Table I, 56")
        self.assertTrue(help_text["provision"]["in_force"])
        self.assertFalse(
            describe_sale_type(None, "EIGHTH SCHEDULE Table 1", "73")["provision"]["in_force"],
            "Hybrid vehicles were in the schedule until 30 June 2026",
        )
        self.assertFalse(any(describe_sale_type("No such type", "SRO 1", "2").values()))

    def test_everybody_on_the_desk_may_read_them(self):
        frappe.set_user(self.user("Sales User"))  # nosemgrep
        self.assertTrue(find_provisions(None, "tractors"))
        self.assertRaises(frappe.PermissionError, self.provision)
        self.assertTrue(fbr_provisions.get_provisions())
