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

    def test_saudi_reads_its_pack_with_the_same_numbers(self):
        """السعودية بعد حزمتها (P2): كل قراءة تعطي أرقام الجسر القديمة بالحرف.

        الأرقام المتوقعة مكتوبة هنا صريحة (من صورة ما قبل المرحلة): لو تغيّر
        قرش واحد أو نسبة، يفشل التست — وهذا هو إثبات «صفر تغيير سلوك».
        """
        pack = get_tax_pack("SA")
        self.assertFalse(pack["has_income_tax"])
        self.assertIsNone(pack["tax_table_code"])
        self.assertEqual(
            {key: _num(value) for key, value in pack["insurance"].items()},
            {
                "min_base": "1500",
                "max_base": "45000",
                "employee_rate": "9.75",
                "employer_rate": "11.75",
                "hazard_rate": "2",
                "hazard_min_base": "1500",
                "hazard_max_base": "45000",
            },
        )
        self.assertTrue(insurance_uses_live_pack("SA"))
        # النظام القديم ثابت 9.75/11.75، والنظام الجديد يتبع شريحة المعاش
        # السارية في تاريخ الدورة (9.5% حتى 30 يونيو 2026 ثم 10%).
        expected = {
            date(2026, 1, 1): {(True, False): ("9.75", "11.75"), (True, True): ("10.25", "12.25")},
            date(2026, 7, 1): {(True, False): ("9.75", "11.75"), (True, True): ("10.75", "12.75")},
            date(2027, 1, 1): {(True, False): ("9.75", "11.75"), (True, True): ("10.75", "12.75")},
        }
        for day, cases in expected.items():
            for (national, new_law), (employee, employer) in {
                **cases,
                (False, False): ("0", "2"),
                (False, True): ("0", "2"),
            }.items():
                with self.subTest(day=str(day), national=national, new_law=new_law):
                    config = pack_insurance_config("SA", is_saudi_national=national, on_date=day, is_new_law=new_law)
                    self.assertEqual(_num(config["employee_rate"]), employee)
                    self.assertEqual(_num(config["employer_rate"]), employer)
        # بعد 1 يوليو 2026: معاش 10% + ساند 0.75 = 10.75، ومع أخطار 2% = 12.75.
        july_2026 = pack_insurance_config("SA", on_date=date(2026, 7, 15), is_new_law=True)
        self.assertEqual(_num(july_2026["employee_rate"]), "10.75")
        self.assertEqual(_num(july_2026["employer_rate"]), "12.75")
        # المقيم: أخطار 2% على أساس بحد أدنى 400.
        expat = pack_insurance_config("SA", is_saudi_national=False, on_date=date(2026, 7, 15))
        self.assertEqual(_num(expat["min_base"]), "400")
        self.assertEqual(_num(expat["hazard_min_base"]), "400")
        self.assertEqual(_num(expat["employee_rate"]), "0")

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
        # السعودية بعد حزمتها (P2): أكواد قيمتها المضافة من حزمتها، ولا نسب
        # خصم منبع فيها (البند مقفول على مصر حتى تُتحقق نسب هيئة الزكاة).
        self.assertEqual(
            sorted((code, _num(rate)) for code, _name, rate, _cat, _rec in _pack_tax_codes("SA")),
            [("VAT-0-EXEMPT", "0"), ("VAT-0-EXPORT", "0"), ("VAT-15", "15")],
        )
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
