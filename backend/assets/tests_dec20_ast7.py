"""AST-7 (منخفض): إهلاك المتناقص — التحويل للقسط الثابت.

قبل الإصلاح كان القسط صغيرًا طوال العمر ثم يُبتلع المتبقي كله في الشهر
الأخير (2,799.50 شهريًا ثم 81,185.62 في ديسمبر). بعد الإصلاح يُحوَّل
للقسط الثابت عند التقاطع، فلا تسوية ضخمة، والإجمالي على العمر = القابل
للإهلاك.
"""

import datetime
from decimal import Decimal

from django.test import override_settings

from assets.models import Asset
from assets.services import depreciation_schedule

from .tests_methods import AssetMethodsTests


@override_settings(TEST_TODAY=datetime.date(2031, 12, 31))  # بعد نهاية جدول 60 شهرًا
class DecliningSwitchTests(AssetMethodsTests):
    def _asset_ddb(self):
        return self._asset(
            method=Asset.Method.DECLINING_BALANCE,
            cost="500000",
            life=60,
            salvage="0",
            declining_rate=Decimal("200"),
            start=datetime.date(2026, 1, 1),
        )

    def test_projection_has_no_huge_last_month(self):
        asset = self._asset_ddb()
        schedule = depreciation_schedule(asset)
        projection = schedule["units"][0]["projection"]
        self.assertEqual(len(projection), 60)
        amounts = [Decimal(row["amount"]) for row in projection]
        # قبل الإصلاح كان آخر شهر نحو 29 ضعف سابقه.
        self.assertLessEqual(amounts[-1], amounts[-2] * Decimal("1.5"))
        self.assertEqual(sum(amounts), Decimal("500000.00"))

    def test_switch_makes_late_months_straight_line(self):
        asset = self._asset_ddb()
        amounts = [Decimal(r["amount"]) for r in depreciation_schedule(asset)["units"][0]["projection"]]
        # في آخر سنتين الفرق بين شهرين متتاليين صغير (قسط ثابت) لا متناقص.
        self.assertLess(abs(amounts[-1] - amounts[-2]), Decimal("50"))
