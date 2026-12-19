"""مراجعة ١٨ ديسمبر — استبعاد أصل بتاريخ مستقبلي.

استبعاد بتاريخ لم يأتِ بعد كان يُرحّل إهلاكًا جزئيًا وقيد بيع ويغلق الأصل
فورًا: حدث لم يقع يقلب القيمة الدفترية وأرباح/خسائر اليوم.
"""

import datetime
from decimal import Decimal

from assets.models import Asset
from assets.services import dispose_asset
from assets.tests import AssetsTestBase


class FutureDisposalDateTests(AssetsTestBase):
    # «اليوم» في هذه القاعدة 2027-03-01 (AssetsTestBase).

    def _ready_asset(self):
        data = self._create_asset(cost="120000", life=12)
        self._fund(self.cash)
        self._acquire_cash(data["id"])
        return Asset.objects.get(pk=data["id"])

    def test_future_disposal_is_refused_and_asset_stays_active(self):
        asset = self._ready_asset()
        with self.assertRaisesMessage(ValueError, "في المستقبل"):
            dispose_asset(asset, datetime.date(2027, 6, 1), Decimal("0"), user=self.user)
        asset.refresh_from_db()
        self.assertEqual(asset.status, Asset.Status.ACTIVE)
        self.assertEqual(asset.accumulated_depreciation, Decimal("0"))

    def test_disposal_today_is_allowed(self):
        asset = self._ready_asset()
        disposal = dispose_asset(asset, datetime.date(2027, 3, 1), Decimal("0"), user=self.user)
        asset.refresh_from_db()
        self.assertEqual(asset.status, Asset.Status.DISPOSED)
        self.assertIsNotNone(disposal.journal_entry_id)
