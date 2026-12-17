"""بند 4/4 — لا تشغيل إهلاك شهر لم يبدأ بعد.

تشغيل 2027-06 في ديسمبر 2026 كان يقيّد مصروفًا ومجمع إهلاك لشهور لم تقع
(36,000 على أصل 120,000/60 شهرًا)، فتتأثر تقارير الفترة الحالية بلا تمييز
بين مجدول ومرحّل. الشهر المستقبلي يُرفض، والشهر الحالي والماضي يمرّان.
"""

import datetime

from django.test import TestCase, override_settings
from django.utils import timezone

from assets.models import AssetDepreciation
from assets.services import run_monthly_depreciation
from assets.tests import AssetsTestBase, make_company

FROZEN_TODAY = datetime.date(2027, 3, 1)


@override_settings(TEST_TODAY=FROZEN_TODAY)
class FrozenClockDepreciationGuardTests(AssetsTestBase):
    """بساعة المشروع المثبَّتة: الشهر التالي مرفوض، والشهر الحالي يمر."""

    def test_next_month_is_refused(self):
        self._fund(self.cash)
        asset = self._create_asset(cost="120000", life=12)
        self._acquire_cash(asset["id"])
        next_month = (FROZEN_TODAY.replace(day=1) + datetime.timedelta(days=32)).replace(day=1)
        resp = self.client.post(
            f"/api/assets/depreciation-runs/?company={self.company.id}",
            {"year": next_month.year, "month": next_month.month},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(AssetDepreciation.objects.filter(asset_id=asset["id"]).exists())

    def test_current_month_is_refused_before_month_end(self):
        # البند ٥/٣ من مراجعة ١٧ ديسمبر: الشهر الحالي لا يُهلَك قبل نهايته
        # (كان يمر هنا، فيُقيَّد قسط الشهر كاملًا بتاريخ لم يقع).
        self._fund(self.cash)
        asset = self._create_asset(cost="120000", life=12)
        self._acquire_cash(asset["id"])
        resp = self.client.post(
            f"/api/assets/depreciation-runs/?company={self.company.id}",
            {"year": FROZEN_TODAY.year, "month": FROZEN_TODAY.month},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(AssetDepreciation.objects.filter(asset_id=asset["id"]).exists())


class RealClockDepreciationGuardTests(TestCase):
    """بلا تثبيت ساعة: شهر بعد الشهر الحالي فعليًا مرفوض من الخدمة."""

    def test_future_month_rejected_with_real_clock(self):
        company, _branch, admin, _roles = make_company()
        ahead = timezone.localdate().replace(day=1) + datetime.timedelta(days=400)
        with self.assertRaises(ValueError):
            run_monthly_depreciation(company, ahead.year, ahead.month, user=admin)
        self.assertFalse(AssetDepreciation.objects.filter(asset__company=company).exists())
