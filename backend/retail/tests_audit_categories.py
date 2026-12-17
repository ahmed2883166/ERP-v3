"""تدقيق فئات المنتجات: الإنشاء والتعديل والحذف تُسجَّل بفاعلها.

فئة المنتج تصنّف الأصناف وتحدد تقاريرها، فتغييرها تغيير إداري يجب أن
يُعرف فاعله — بنفس نمط تدقيق فئات الأصول (لقطة عند الإنشاء، قديم ← جديد
عند التعديل، ولقطة قبل الحذف). كانت الفئات تُنشأ وتُعدَّل وتُحذف بلا أي
حدث تدقيق.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from audit.models import AuditLog
from retail.models import Category

from .tests import make_company

BASE = "/api/retail/categories/"


class ProductCategoryAuditTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _events(self, category_id, action):
        return AuditLog.objects.filter(
            company=self.company,
            resource_type="product_category",
            object_id=category_id,
            action=action,
        ).order_by("created_at")

    def _create_category(self, name="مواد غذائية"):
        resp = self.client.post(BASE, {"name": name, "description": "أصناف أساسية"}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def test_create_logs_snapshot_and_actor(self):
        data = self._create_category()
        events = self._events(data["id"], "create")
        self.assertEqual(events.count(), 1)
        event = events.first()
        self.assertEqual(event.user, self.user)
        self.assertEqual(event.company, self.company)
        self.assertEqual(event.label, "مواد غذائية")
        snapshot = event.details["snapshot"]
        self.assertEqual(snapshot["name"], "مواد غذائية")
        self.assertEqual(snapshot["description"], "أصناف أساسية")
        self.assertIsNone(snapshot["parent"])

    def test_patch_logs_old_and_new_values(self):
        data = self._create_category()
        resp = self.client.patch(f"{BASE}{data['id']}/", {"name": "مواد غذائية ومشروبات"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        events = self._events(data["id"], "update")
        self.assertEqual(events.count(), 1)
        event = events.first()
        self.assertEqual(event.user, self.user)
        changes = {row["field"]: (row["old"], row["new"]) for row in event.details["changes"]}
        self.assertEqual(changes["name"], ("مواد غذائية", "مواد غذائية ومشروبات"))

    def test_update_without_real_change_writes_no_event(self):
        data = self._create_category()
        resp = self.client.patch(f"{BASE}{data['id']}/", {"name": "مواد غذائية"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._events(data["id"], "update").count(), 0)

    def test_delete_logs_snapshot_after_the_row_is_gone(self):
        data = self._create_category()
        resp = self.client.delete(f"{BASE}{data['id']}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(Category.objects.filter(pk=data["id"]).exists())
        events = self._events(data["id"], "delete")
        self.assertEqual(events.count(), 1)
        event = events.first()
        self.assertEqual(event.user, self.user)
        self.assertEqual(event.company, self.company)
        self.assertEqual(event.label, "مواد غذائية")
        self.assertEqual(event.details["snapshot"]["name"], "مواد غذائية")
