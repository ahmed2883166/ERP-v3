"""تدقيق فئات الأصول: الإنشاء والتعديل والحذف تُسجَّل بفاعلها.

فئة الأصل تحدد الحسابات الافتراضية للأصل، فتغييرها تغيير إداري يجب أن
يُعرف فاعله. كانت الفئات تُنشأ وتُعدَّل وتُحذف بلا أي حدث تدقيق رغم أن
سجل الأصل نفسه مسجَّل — هذه الاختبارات تثبت أن الثلاثة تُكتب أحداثًا على
المورد asset_category، وأن التعديل يحمل القيم القديمة والجديدة.
"""

from assets.models import AssetCategory
from audit.models import AuditLog

from .tests import AssetsTestBase


class AssetCategoryAuditTests(AssetsTestBase):
    def _events(self, category_id, action):
        return AuditLog.objects.filter(
            company=self.company,
            resource_type="asset_category",
            object_id=category_id,
            action=action,
        ).order_by("created_at")

    def _create_category(self, code="vehicles2", name="سيارات"):
        resp = self.client.post(
            f"/api/assets/categories/?company={self.company.id}",
            {"code": code, "name_ar": name},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def test_create_logs_snapshot_and_actor(self):
        data = self._create_category()
        events = self._events(data["id"], "create")
        self.assertEqual(events.count(), 1)
        event = events.first()
        self.assertEqual(event.user, self.user)
        self.assertEqual(event.company, self.company)
        self.assertIn("vehicles2", event.label)
        self.assertIn("سيارات", event.label)
        snapshot = event.details["snapshot"]
        self.assertEqual(snapshot["code"], "vehicles2")
        self.assertEqual(snapshot["name_ar"], "سيارات")
        self.assertTrue(snapshot["is_active"])

    def test_patch_logs_old_and_new_values(self):
        data = self._create_category()
        resp = self.client.patch(
            f"/api/assets/categories/{data['id']}/?company={self.company.id}",
            {"name_ar": "سيارات ومعدات"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)

        events = self._events(data["id"], "update")
        self.assertEqual(events.count(), 1)
        event = events.first()
        self.assertEqual(event.user, self.user)
        self.assertEqual(event.company, self.company)
        changes = {row["field"]: (row["old"], row["new"]) for row in event.details["changes"]}
        self.assertEqual(changes["name_ar"], ("سيارات", "سيارات ومعدات"))

    def test_update_without_real_change_writes_no_event(self):
        data = self._create_category()
        resp = self.client.patch(
            f"/api/assets/categories/{data['id']}/?company={self.company.id}",
            {"name_ar": "سيارات"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._events(data["id"], "update").count(), 0)

    def test_delete_logs_snapshot_after_the_row_is_gone(self):
        data = self._create_category()
        resp = self.client.delete(f"/api/assets/categories/{data['id']}/?company={self.company.id}")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(AssetCategory.objects.filter(pk=data["id"]).exists())

        events = self._events(data["id"], "delete")
        self.assertEqual(events.count(), 1)
        event = events.first()
        self.assertEqual(event.user, self.user)
        self.assertEqual(event.company, self.company)
        self.assertIn("vehicles2", event.label)
        self.assertEqual(event.details["snapshot"]["name_ar"], "سيارات")
