"""بند ٥/٣ — إهلاك الشهر الحالي كامل قبل نهايته بقيد مستقبلي.

تشغيل إهلاك الشهر الجاري في منتصفه كان يقيّد قسط الشهر كاملًا بتاريخ آخر
الشهر — تاريخ لم يقع بعد — فيظهر مصروف ومجمع إهلاك لشهر لم ينتهِ، وتتأثر
به تقارير الفترة الحالية وإقفالها. القسط الشهري مصروف شهر كامل، فيُشغَّل
بعد آخر يوم فيه.
"""

import datetime
from decimal import Decimal

from django.test import override_settings

from assets.models import AssetDepreciation
from assets.services import run_monthly_depreciation
from assets.tests import AssetsTestBase

MID_MONTH = datetime.date(2027, 3, 15)


@override_settings(TEST_TODAY=MID_MONTH)
class CurrentMonthDepreciationNotDueTests(AssetsTestBase):
    def _acquired_asset(self):
        self._fund(self.cash)
        asset = self._create_asset(cost="120000", life=12)
        self._acquire_cash(asset["id"])
        return asset

    def test_current_month_before_month_end_is_refused(self):
        asset = self._acquired_asset()
        with self.assertRaises(ValueError) as ctx:
            run_monthly_depreciation(self.company, MID_MONTH.year, MID_MONTH.month, user=self.user)
        self.assertIn("لم يستحق بعد", str(ctx.exception))
        self.assertFalse(AssetDepreciation.objects.filter(asset_id=asset["id"]).exists())

    def test_previous_month_still_posts(self):
        asset = self._acquired_asset()
        previous = MID_MONTH.replace(day=1) - datetime.timedelta(days=1)
        result = run_monthly_depreciation(self.company, previous.year, previous.month, user=self.user)
        self.assertGreater(Decimal(result["total_amount"]), Decimal("0"))
        self.assertTrue(AssetDepreciation.objects.filter(asset_id=asset["id"]).exists())

    def test_month_passes_once_it_has_ended(self):
        asset = self._acquired_asset()
        after = MID_MONTH.replace(day=1) + datetime.timedelta(days=40)
        with override_settings(TEST_TODAY=after):
            result = run_monthly_depreciation(self.company, MID_MONTH.year, MID_MONTH.month, user=self.user)
        self.assertGreater(Decimal(result["total_amount"]), Decimal("0"))
        self.assertTrue(AssetDepreciation.objects.filter(asset_id=asset["id"]).exists())
