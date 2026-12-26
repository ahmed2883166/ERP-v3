"""المحرك يقرأ أرقام البلد من حزمته، وليس من ثوابت في الكود.

بعد تحويل محرك المرتبات والتقارير وبذر الضرائب إلى `countries.services`،
هذا التست يثبت:
  * مصر تُقرأ من حزمتها في قاعدة البيانات (نفس القيم التي كانت في الكود).
  * بلد بلا حزمة بعد (السعودية) يبقى على سلوكه القديم بالحرف عبر الجسر.
  * بذر أكواد الضريبة ونسب الخصم يخرج نفس الصفوف التي كان يخرجها من الثوابت.
"""

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.test import TestCase

from countries.services import (
    contract_types_for_country,
    get_tax_pack,
    insurance_config,
    insurance_entry_for_date,
    insurance_history_for,
    insurance_uses_live_pack,
    named_contract_type_codes,
    pack_insurance_config,
)
from hr import tax_packs as legacy_packs
from tax.services import _pack_tax_codes, _pack_wht_rates

GOLDEN = Path(settings.BASE_DIR) / "countries" / "golden" / "egypt_baseline.json"

DATES = (date(2026, 1, 1), date(2026, 7, 1), date(2027, 1, 1))


def _num(value):
    text = format(Decimal(str(value)), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


class EngineReadsPackTests(TestCase):
    def test_egypt_pack_shape_matches_engine_expectations(self):
        pack = get_tax_pack("EG")
        self.assertEqual(pack["code"], "EG")
        self.assertEqual(pack["name_ar"], "مصر")
        self.assertTrue(pack["has_income_tax"])
        self.assertEqual(pack["tax_table_code"], "EG_INCOME_TAX")
        self.assertEqual(set(pack["insurance"]), {"min_base", "max_base", "employee_rate", "employer_rate"})

    def test_egypt_insurance_matches_legacy_numbers(self):
        for day in DATES:
            with self.subTest(day=str(day)):
                new = {key: _num(value) for key, value in pack_insurance_config("EG", on_date=day).items()}
                old = {key: _num(value) for key, value in legacy_packs.pack_insurance_config("EG", on_date=day).items()}
                self.assertEqual(new, old)
                self.assertEqual(
                    insurance_entry_for_date("EG", day)[1], legacy_packs.insurance_entry_for_date("EG", day)[1]
                )

    def test_egypt_insurance_history_matches_legacy(self):
        new = [(row["valid_from"], _num(row["min_base"]), _num(row["max_base"])) for row in insurance_history_for("EG")]
        old = [
            (row["valid_from"], _num(row["min_base"]), _num(row["max_base"]))
            for row in legacy_packs.insurance_history_for("EG")
        ]
        self.assertEqual(new, old)

    def test_egypt_live_pack_flag_and_contract_types(self):
        self.assertFalse(insurance_uses_live_pack("EG"))
        self.assertEqual(
            [item["code"] for item in contract_types_for_country("EG")],
            [item["code"] for item in legacy_packs.contract_types_for_country("EG")],
        )
        self.assertEqual(named_contract_type_codes("EG"), legacy_packs.named_contract_type_codes("EG"))

    def test_country_without_pack_keeps_old_behaviour(self):
        """السعودية بلا حزمة بعد: كل قراءة تبقى كما كانت (نفس الأرقام والنسب)."""
        old = legacy_packs.get_tax_pack("SA")
        new = get_tax_pack("SA")
        self.assertEqual(new["has_income_tax"], old["has_income_tax"])
        self.assertEqual(new["tax_table_code"], old["tax_table_code"])
        self.assertEqual(
            {key: _num(value) for key, value in new["insurance"].items()},
            {key: _num(value) for key, value in old["insurance"].items()},
        )
        self.assertTrue(insurance_uses_live_pack("SA"))
        for day in DATES:
            with self.subTest(day=str(day)):
                self.assertEqual(
                    {key: _num(value) for key, value in pack_insurance_config("SA", on_date=day).items()},
                    {key: _num(value) for key, value in legacy_packs.pack_insurance_config("SA", on_date=day).items()},
                )

    def test_seed_values_come_from_pack(self):
        """البذر يخرج نفس الأكواد والنسب المحفوظة في الصورة الذهبية."""
        golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
        expected_codes = sorted(
            (row["code"], row["name_ar"], row["rate"], row["category"], row["is_recoverable"])
            for row in golden["tax_codes"]
        )
        actual_codes = sorted((c, n, _num(r), str(cat), bool(rec)) for c, n, r, cat, rec in _pack_tax_codes("EG"))
        self.assertEqual(actual_codes, expected_codes)
        expected_wht = sorted((row["name"], row["rate"]) for row in golden["wht_rates"])
        actual_wht = sorted((n, _num(r)) for n, r in _pack_wht_rates("EG"))
        self.assertEqual(actual_wht, expected_wht)
        # بلد بلا حزمة لا يُبذر له شيء (وبوابة البلد تقصر البذر على مصر أصلًا).
        self.assertEqual(list(_pack_tax_codes("SA")), [])
        self.assertEqual(list(_pack_wht_rates("SA")), [])

    def test_unknown_country_still_raises(self):
        from django.core.exceptions import ValidationError

        with self.assertRaises(ValidationError):
            get_tax_pack("ZZ")

    def test_insurance_config_helper_agrees_with_engine_helper(self):
        self.assertEqual(
            {key: _num(value) for key, value in insurance_config("EG", on_date=date(2026, 7, 1)).items()},
            {key: _num(value) for key, value in pack_insurance_config("EG", on_date=date(2026, 7, 1)).items()},
        )
