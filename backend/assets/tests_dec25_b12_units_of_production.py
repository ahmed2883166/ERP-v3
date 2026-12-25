"""بند ٤٥ (ب12) — وحدات الإنتاج لا تُهلَك بالزمن.

التقرير: «مجمع 50,000 بدل 30,000 وربح تخلص 25,000 بدل 5,000» لأصل بوحدات
الإنتاج انتهى عمره الزمني. هذا التست يفحص المسارين اللذين ينتجان الرقم:
الترحيل الشهري (`run_monthly_depreciation`) وجدول الإهلاك
(`depreciation_schedule`).

50,000 تكلفة على 100 وحدة = 500 للوحدة، وإنتاج 60 وحدة = 30,000 مجمعًا
مهما مرّ من شهور — والعمر الزمني هنا 6 شهور، والتشغيل 8 شهور.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from assets import tests_methods
from assets.services import depreciation_schedule, record_production, run_monthly_depreciation


class UnitsOfProductionNotWrittenOffByTimeTests(TestCase):
    setUp = tests_methods.AssetMethodsTests.setUp
    _asset = tests_methods.AssetMethodsTests._asset

    def _production_asset(self):
        asset = self._asset(
            method="UNITS_OF_PRODUCTION",
            cost="50000",
            life=6,
            total_units=Decimal("100"),
        )
        record_production(
            asset,
            units=Decimal("60"),
            production_date=datetime.date(2026, 1, 10),
            user=self.user,
        )
        return asset

    def _run_months(self, count):
        for month in range(1, count + 1):
            run_monthly_depreciation(self.company, 2026, month, user=self.user)

    def test_accumulated_follows_production_even_after_useful_life_ends(self):
        asset = self._production_asset()
        # 8 شهور: شهران بعد نهاية العمر الزمني (6).
        self._run_months(8)

        asset.refresh_from_db()
        self.assertEqual(asset.accumulated_depreciation, Decimal("30000"))
        self.assertEqual(asset.original_cost - asset.accumulated_depreciation, Decimal("20000"))

    def test_schedule_shows_no_time_based_projection(self):
        asset = self._production_asset()
        self._run_months(8)

        schedule = depreciation_schedule(asset, as_of=datetime.date(2026, 9, 30))
        unit = schedule["units"][0]
        self.assertEqual(Decimal(unit["accumulated"]), Decimal("30000"))
        self.assertEqual(Decimal(unit["net_book_value"]), Decimal("20000"))
        # لا إسقاط زمني لوحدات الإنتاج: الرقم لا يُمسح في نهاية العمر.
        self.assertEqual(unit["projection"], [])
