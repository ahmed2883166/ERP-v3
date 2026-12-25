"""تدقيق بيانات الأصل الأساسية: الإنشاء والتعديل والحذف تُسجَّل.

حركات الاقتناء والإهلاك والاستبعاد مسجّلة في assets/services.py، لكنها سجل
حركات لا يُظهر من أنشأ بيانات الأصل أو عدّلها أو حذفها. هذه الاختبارات تثبت
أن الإنشاء والتعديل والحذف تُكتب أحداثًا تحمل الفاعل، والتعديل يحمل القيم
القديمة والجديدة.
"""

from assets.models import Asset
from audit.models import AuditLog

from .tests import AssetsTestBase


class AssetMasterDataAuditTests(AssetsTestBase):
    def _updates(self, asset_id):
        return AuditLog.objects.filter(
            company=self.company,
            resource_type="asset",
            object_id=asset_id,
            action="update",
        ).order_by("created_at", "pk")

    def _events(self, asset_id, action):
        return AuditLog.objects.filter(
            company=self.company,
            resource_type="asset",
            object_id=asset_id,
            action=action,
        ).order_by("created_at", "pk")

    def test_create_logs_snapshot_and_actor(self):
        data = self._create_asset()
        events = self._events(data["id"], "create")
        self.assertEqual(events.count(), 1)
        event = events.first()
        self.assertEqual(event.user, self.user)
        self.assertIn(data["code"], event.label)
        snapshot = event.details["snapshot"]
        # الاسم مولّد من الشجرة: مسار الفئة + الكود.
        self.assertIn(data["code"], snapshot["name_ar"])
        self.assertEqual(snapshot["status"], Asset.Status.ACTIVE)
        self.assertEqual(snapshot["useful_life_months"], 12)

    def test_delete_logs_snapshot_after_the_row_is_gone(self):
        data = self._create_asset()
        resp = self.client.delete(f"/api/assets/assets/{data['id']}/?company={self.company.id}")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(Asset.objects.filter(pk=data["id"]).exists())

        events = self._events(data["id"], "delete")
        self.assertEqual(events.count(), 1)
        event = events.first()
        self.assertEqual(event.user, self.user)
        self.assertEqual(event.company, self.company)
        self.assertIn(data["code"], event.label)
        self.assertIn(data["code"], event.details["snapshot"]["name_ar"])

    def test_refused_delete_of_acquired_asset_writes_no_event(self):
        data = self._create_asset()
        self._fund(self.cash, "200000")
        self._acquire_cash(data["id"])
        resp = self.client.delete(f"/api/assets/assets/{data['id']}/?company={self.company.id}")
        self.assertNotEqual(resp.status_code, 204)
        self.assertTrue(Asset.objects.filter(pk=data["id"]).exists())
        self.assertEqual(self._events(data["id"], "delete").count(), 0)

    def test_patch_logs_old_and_new_values(self):
        data = self._create_asset()
        resp = self.client.patch(
            f"/api/assets/assets/{data['id']}/?company={self.company.id}",
            {"distinguisher": "لوحة 999", "location": "المخزن ب", "custodian": "أحمد الشاعر"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)

        events = self._updates(data["id"])
        self.assertEqual(events.count(), 1)
        event = events.first()
        self.assertEqual(event.user, self.user)
        self.assertEqual(event.company, self.company)
        self.assertIn(data["code"], event.label)
        self.assertIn("لوحة 999", event.label)

        changes = {row["field"]: (row["old"], row["new"]) for row in event.details["changes"]}
        # الاسم مولّد: تغيير التمييز بيعيد التسمية، والتدقيق بيسجّل الفرق.
        self.assertIn("لوحة 999", changes["name_ar"][1])
        self.assertEqual(changes["location"], ("", "المخزن ب"))
        self.assertEqual(changes["custodian"], ("", "أحمد الشاعر"))

    def test_update_without_real_change_writes_no_event(self):
        data = self._create_asset()
        resp = self.client.patch(
            f"/api/assets/assets/{data['id']}/?company={self.company.id}",
            {"location": ""},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._updates(data["id"]).count(), 0)

    def test_each_edit_is_its_own_event_and_relations_are_recorded_as_ids(self):
        data = self._create_asset()
        vehicle = self._category("vehicle")
        for payload in ({"custodian": "أحمد"}, {"category": vehicle.pk}):
            resp = self.client.patch(
                f"/api/assets/assets/{data['id']}/?company={self.company.id}", payload, format="json"
            )
            self.assertEqual(resp.status_code, 200, resp.content)

        events = self._updates(data["id"])
        self.assertEqual(events.count(), 2)
        self.assertEqual([row["field"] for row in events[0].details["changes"]], ["custodian"])
        # تغيير الفئة بيعيد توليد الاسم، فيظهر معه name_ar في نفس الحدث.
        changes = {row["field"]: row for row in events[1].details["changes"]}
        self.assertIn("name_ar", changes)
        category_change = changes["category"]
        self.assertEqual(category_change["field"], "category")
        self.assertEqual(category_change["new"], vehicle.pk)
        self.assertEqual(Asset.objects.get(pk=data["id"]).category_id, vehicle.pk)
