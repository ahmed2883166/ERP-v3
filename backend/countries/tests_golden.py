"""الصورة الذهبية: سلوك البلد اليوم محفوظ في ملف، والحزمة يجب أن تطابقه.

الملف `countries/golden/egypt_baseline.json` التُقط من الكود القائم قبل
التحويل (`manage.py dump_country_baseline --country EG`). هذا التست يقارن
مخرج الأمر نفسه بالملف: أي فرق في رقم أو تسمية عربية يفشل، حتى لو بدا
الفرق بسيطًا. هكذا يبقى «صفر تغيير سلوك» محروسًا بعد شطب الثوابت القديمة.
"""

import json
from pathlib import Path

from django.conf import settings
from django.test import TestCase

from countries.management.commands.dump_country_baseline import build_baseline

GOLDEN = Path(settings.BASE_DIR) / "countries" / "golden" / "egypt_baseline.json"


class EgyptGoldenBaselineTests(TestCase):
    def test_golden_file_exists(self):
        self.assertTrue(GOLDEN.exists(), f"ملف الصورة الذهبية غير موجود: {GOLDEN}")

    def test_baseline_matches_golden_snapshot(self):
        expected = json.loads(GOLDEN.read_text(encoding="utf-8"))
        actual = build_baseline("EG")
        self.assertEqual(actual["country"], expected["country"])
        for section in (
            "chart",
            "tax_codes",
            "wht_rates",
            "income_tax_versions",
            "insurance_history",
            "insurance_config",
            "insurance_state",
            "income_tax",
            "leave_defaults",
            "verification",
        ):
            with self.subTest(section=section):
                self.assertEqual(actual[section], expected[section])

    def test_golden_covers_the_whole_chart(self):
        expected = json.loads(GOLDEN.read_text(encoding="utf-8"))
        # 77: 4315 «إيرادات باقات منتهية» و1130 «شيكات برسم التحصيل»،
        # و4235/4240 لتعجيل سداد الأقساط (countries/0007). الصورة تُقارن
        # بالقالب في الكود، فتزيد بعدد حساباته.
        self.assertEqual(len(expected["chart"]), 77)
        self.assertEqual(len({row["code"] for row in expected["chart"]}), 77)
