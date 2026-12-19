"""L-005: عكس نقل أصل مكتمل كمستند، لا تعديل يدوي على الأصل.

قبل الإصلاح: النقل المكتمل نهائي — `cancel_asset_movement` يرفض غير المفتوح،
ولا يوجد أي عكس، فتصحيح نقل أُكمل بالخطأ يحتاج تعديل الأصل يدويًا بلا مستند.
"""

import datetime


from assets.models import AssetMovement
from assets.services import (
    cancel_asset_movement,
    complete_asset_movement,
    create_asset_movement,
    reverse_asset_movement,
)
from assets.tests import AssetsTestBase


class AssetMovementReversalTests(AssetsTestBase):
    def _movement(self, asset, **kwargs):
        return create_asset_movement(
            self.company,
            asset,
            movement_date=datetime.date(2026, 3, 1),
            reason="نقل تجريبي",
            user=self.user,
            **kwargs,
        )

    def test_completed_movement_can_be_reversed_and_asset_returns(self):
        created = self._create_asset()
        asset = self._asset(created["id"])
        original = (asset.branch_id, asset.custodian, asset.location)
        movement = self._movement(asset, to_custodian="أمين جديد", to_location="المخزن الثاني")
        complete_asset_movement(movement, user=self.user)
        asset.refresh_from_db()
        self.assertEqual(asset.custodian, "أمين جديد")

        reversed_movement = reverse_asset_movement(movement, user=self.user, reason="أُكمل بالخطأ")
        self.assertEqual(reversed_movement.status, AssetMovement.Status.REVERSED)
        self.assertIsNotNone(reversed_movement.reversed_at)
        asset.refresh_from_db()
        self.assertEqual((asset.branch_id, asset.custodian, asset.location), original)

    def test_open_movement_is_cancelled_not_reversed(self):
        created = self._create_asset()
        asset = self._asset(created["id"])
        movement = self._movement(asset, to_custodian="أمين جديد")
        with self.assertRaises(ValueError):
            reverse_asset_movement(movement, user=self.user)
        self.assertEqual(cancel_asset_movement(movement, user=self.user).status, AssetMovement.Status.CANCELLED)

    def test_reversal_twice_is_refused(self):
        created = self._create_asset()
        asset = self._asset(created["id"])
        movement = self._movement(asset, to_custodian="أمين جديد")
        complete_asset_movement(movement, user=self.user)
        reverse_asset_movement(movement, user=self.user)
        with self.assertRaises(ValueError):
            reverse_asset_movement(movement, user=self.user)

    def test_older_movement_cannot_be_reversed_after_a_newer_one(self):
        created = self._create_asset()
        asset = self._asset(created["id"])
        first = self._movement(asset, to_custodian="أول")
        complete_asset_movement(first, user=self.user)
        second = create_asset_movement(
            self.company,
            asset,
            movement_date=datetime.date(2026, 4, 1),
            to_custodian="ثاني",
            reason="نقل لاحق",
            user=self.user,
        )
        complete_asset_movement(second, user=self.user)
        with self.assertRaises(ValueError):
            reverse_asset_movement(first, user=self.user)
        asset.refresh_from_db()
        self.assertEqual(asset.custodian, "ثاني")

    def test_api_reverse_endpoint(self):
        created = self._create_asset()
        asset = self._asset(created["id"])
        movement = self._movement(asset, to_custodian="أمين جديد")
        complete_asset_movement(movement, user=self.user)
        resp = self.client.post(
            f"/api/assets/movements/{movement.pk}/reverse/?company={self.company.id}",
            {"reason": "أُكمل بالخطأ"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], AssetMovement.Status.REVERSED)
        asset.refresh_from_db()
        self.assertNotEqual(asset.custodian, "أمين جديد")

    def test_reversal_is_logged(self):
        from audit.models import AuditLog

        created = self._create_asset()
        asset = self._asset(created["id"])
        movement = self._movement(asset, to_custodian="أمين جديد")
        complete_asset_movement(movement, user=self.user)
        reverse_asset_movement(movement, user=self.user, reason="أُكمل بالخطأ")
        self.assertTrue(AuditLog.objects.filter(company=self.company, action="reverse", object_id=asset.pk).exists())

    def test_movement_without_a_source_branch_snapshot_is_refused(self):
        created = self._create_asset()
        asset = self._asset(created["id"])
        movement = self._movement(asset, to_custodian="أمين جديد")
        complete_asset_movement(movement, user=self.user)
        # مستند ناقص بلا لقطة فرع مصدر: لا نعلّمه معكوسًا والأصل يبقى على الوجهة.
        AssetMovement.objects.filter(pk=movement.pk).update(from_branch=None)
        movement.refresh_from_db()
        with self.assertRaises(ValueError):
            reverse_asset_movement(movement, user=self.user)
        movement.refresh_from_db()
        self.assertEqual(movement.status, AssetMovement.Status.COMPLETED)
