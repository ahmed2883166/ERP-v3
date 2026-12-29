"""إصدار جدول الضريبة لقانون 175/2023 وفترته (٢٨ كانون الأول ٢٠٢٦).

قانون 175/2023 نُشر في ٣٠ أكتوبر ٢٠٢٣ وعمل به من اليوم التالي، وقانون
7/2024 عمل به على المرتبات من أول الشهر التالي لنشره (٢١ فبراير ٢٠٢٤) أي
١ مارس ٢٠٢٤. فالفترة بينهما إصدار مستقل: شرائح 175/2023 وإعفاء 15,000
(قانون 30/2023)، ثم شرائح 7/2024 وإعفاء 20,000. الإصداران لا يتداخلان.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from hr.models import TaxTableVersion


class TaxVersion175Tests(TestCase):
    def _version(self, day):
        return TaxTableVersion.effective_for("EG", day)

    def test_november_2023_uses_the_175_2023_version(self):
        version = self._version(datetime.date(2023, 11, 15))
        self.assertEqual(version.valid_from, datetime.date(2023, 10, 31))
        self.assertEqual(version.annual_personal_exemption, Decimal("15000"))
        first = version.bracket_groups[0]["brackets"][0]
        self.assertEqual(first, {"up_to": "30000", "rate": "0"})

    def test_february_2024_still_uses_the_175_2023_version(self):
        version = self._version(datetime.date(2024, 2, 15))
        self.assertEqual(version.valid_from, datetime.date(2023, 10, 31))

    def test_march_2024_uses_the_7_2024_version(self):
        version = self._version(datetime.date(2024, 3, 15))
        self.assertEqual(version.valid_from, datetime.date(2024, 3, 1))
        self.assertEqual(version.annual_personal_exemption, Decimal("20000"))
        first = version.bracket_groups[0]["brackets"][0]
        self.assertEqual(first, {"up_to": "40000", "rate": "0"})
