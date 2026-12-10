"""استبعاد أصل في نفس شهر قسط مرحّل: يُعكس القسط الزائد ويُحتسب
المستحق حتى تاريخ الاستبعاد، ويُرحَّل الاستبعاد، ويُحدَّث السجل."""

import datetime
from decimal import Decimal

from assets.models import Asset, AssetDepreciation
from assets.services import dispose_asset
from assets.tests import AssetsTestBase


class DisposalSameMonthTests(AssetsTestBase):
    def _ready_asset(self):
        data = self._create_asset(cost="120000", life=12)
        self._fund(self.cash)
        self._acquire_cash(data["id"])
        return Asset.objects.get(pk=data["id"])

    def test_disposal_after_monthly_installment_reverses_and_recomputes(self):
        asset = self._ready_asset()
        self._run(year=2027, month=1)  # قسط يناير كامل: 10,000
        asset.refresh_from_db()
        self.assertEqual(asset.accumulated_depreciation, Decimal("10000.00"))
        disposal = dispose_asset(asset, datetime.date(2027, 1, 15), Decimal("0"), user=self.user)
        asset.refresh_from_db()
        # القسط الكامل عُكس، والمستحق حتى 15 يناير فقط
        self.assertLess(asset.accumulated_depreciation, Decimal("10000.00"))
        self.assertGreater(asset.accumulated_depreciation, Decimal("0"))
        self.assertEqual(asset.status, Asset.Status.DISPOSED)
        self.assertEqual(disposal.journal_entry.branch_id, asset.branch_id)
        effective = AssetDepreciation.objects.filter(
            asset=asset, journal_entry__status="POSTED"
        )
        total = sum((d.amount for d in effective), Decimal("0"))
        self.assertEqual(total, asset.accumulated_depreciation)

    def test_disposal_before_any_installment_unchanged(self):
        asset = self._ready_asset()
        dispose_asset(asset, datetime.date(2027, 1, 15), Decimal("0"), user=self.user)
        asset.refresh_from_db()
        self.assertEqual(asset.status, Asset.Status.DISPOSED)
        self.assertGreater(asset.accumulated_depreciation, Decimal("0"))
        self.assertLess(asset.accumulated_depreciation, Decimal("10000.00"))
