"""AST-3 — أحداث القيمة بتاريخ مستقبلي مرفوضة.

اضمحلال أو إعادة تقييم بتاريخ لم يأتِ بعد كانا يُرحَّلان فورًا، فيتغيّر
مصروف وقيمة دفترية اليوم بحدث لم يقع.
"""

import datetime
from decimal import Decimal

from assets.models import Asset
from assets.services import create_asset_movement, record_impairment, record_revaluation
from assets.tests import AssetsTestBase
from core.models import Branch


class FutureValueEventTests(AssetsTestBase):
    # «اليوم» في هذه القاعدة 2027-03-01.

    def _ready_asset(self):
        data = self._create_asset(cost="120000", life=12)
        self._fund(self.cash)
        self._acquire_cash(data["id"])
        return Asset.objects.get(pk=data["id"])

    def test_future_impairment_refused(self):
        asset = self._ready_asset()
        with self.assertRaisesMessage(ValueError, "في المستقبل"):
            record_impairment(asset, Decimal("1000"), datetime.date(2027, 6, 1), user=self.user)
        asset.refresh_from_db()
        self.assertEqual(asset.accumulated_depreciation, Decimal("0"))

    def test_future_revaluation_refused(self):
        asset = self._ready_asset()
        with self.assertRaisesMessage(ValueError, "في المستقبل"):
            record_revaluation(asset, Decimal("150000"), datetime.date(2027, 6, 1), user=self.user)

    def test_future_movement_refused(self):
        asset = self._ready_asset()
        other = Branch.objects.create(company=self.company, name="فرع النقل")
        with self.assertRaisesMessage(ValueError, "في المستقبل"):
            create_asset_movement(
                self.company,
                asset,
                to_branch=other,
                movement_date=datetime.date(2027, 6, 1),
                user=self.user,
            )
        self.assertFalse(asset.movements.exists())

    def test_movement_today_allowed(self):
        asset = self._ready_asset()
        other = Branch.objects.create(company=self.company, name="فرع النقل ٢")
        movement = create_asset_movement(
            self.company,
            asset,
            to_branch=other,
            movement_date=datetime.date(2027, 3, 1),
            user=self.user,
        )
        self.assertIsNotNone(movement.pk)

    def test_impairment_today_allowed(self):
        asset = self._ready_asset()
        adjustment = record_impairment(asset, Decimal("1000"), datetime.date(2027, 3, 1), user=self.user)
        self.assertIsNotNone(adjustment.pk)
