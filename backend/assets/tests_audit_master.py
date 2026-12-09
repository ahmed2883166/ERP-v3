"""تدقيق بيانات الأصل الأساسية: تعديل الاسم/الموقع/العهدة/البيانات يُسجَّل.

حركات الاقتناء والإهلاك والاستبعاد مسجّلة في assets/services.py، لكنها سجل
حركات لا يُظهر من عدّل بيانات الأصل نفسه. هذه الاختبارات تثبت أن التعديل
يُكتب بحدث `update` يحمل القيم القديمة والجديدة والفاعل.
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
        ).order_by("created_at")

    def test_patch_logs_old_and_new_values(self):
        data = self._create_asset()
        resp = self.client.patch(
            f"/api/assets/assets/{data['id']}/?company={self.company.id}",
            {"name_ar": "معدة مطوّرة", "location": "المخزن ب", "custodian": "أحمد الشاعر"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)

        events = self._updates(data["id"])
        self.assertEqual(events.count(), 1)
        event = events.first()
        self.assertEqual(event.user, self.user)
        self.assertEqual(event.company, self.company)
        self.assertIn(data["code"], event.label)
        self.assertIn("معدة مطوّرة", event.label)

        changes = {row["field"]: (row["old"], row["new"]) for row in event.details["changes"]}
        self.assertEqual(changes["name_ar"], ("معدة اختبار", "معدة مطوّرة"))
        self.assertEqual(changes["location"], ("", "المخزن ب"))
        self.assertEqual(changes["custodian"], ("", "أحمد الشاعر"))

    def test_update_without_real_change_writes_no_event(self):
        data = self._create_asset()
        resp = self.client.patch(
            f"/api/assets/assets/{data['id']}/?company={self.company.id}",
            {"name_ar": "معدة اختبار"},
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
        category_change = events[1].details["changes"][0]
        self.assertEqual(category_change["field"], "category")
        self.assertEqual(category_change["new"], vehicle.pk)
        self.assertEqual(Asset.objects.get(pk=data["id"]).category_id, vehicle.pk)
