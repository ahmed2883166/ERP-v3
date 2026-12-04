"""اختبارات بحث وفلترة قائمة مراكز التكلفة (?search=).

مركز التكلفة بلا حالة ولا تاريخ ذي معنى (created_at تلقائي فقط)،
فالفلترة هنا: بحث بالكود/الاسم + فلتر is_active القائم.
"""
from django.test import TestCase
from rest_framework.test import APIClient

from cost_centers.models import CostCenter
from purchasing.tests import make_company


class CostCenterSearchTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        CostCenter.objects.create(
            company=self.company, code="CC-1", name="إدارة عامة")
        CostCenter.objects.create(
            company=self.company, code="CC-2", name="مخازن",
            is_active=False)
        CostCenter.objects.create(
            company=self.company, code="CC-3", name="إدارة المبيعات")

    def _list(self, query=""):
        return self.client.get(
            f"/api/cost_centers/cost-centers/?company={self.company.id}{query}")

    def test_search_by_name_finds(self):
        resp = self._list("&search=إدارة")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            {c["code"] for c in resp.data}, {"CC-1", "CC-3"})

    def test_search_by_code_finds(self):
        resp = self._list("&search=CC-2")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual([c["code"] for c in resp.data], ["CC-2"])

    def test_search_miss_returns_empty(self):
        resp = self._list("&search=غيرموجود")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data, [])

    def test_search_combined_with_is_active(self):
        resp = self._list("&search=عامة&is_active=true")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual([c["code"] for c in resp.data], ["CC-1"])
        resp = self._list("&search=مخازن&is_active=false")
        self.assertEqual([c["code"] for c in resp.data], ["CC-2"])
        # نفس البحث مع is_active=true لا يجد المخزن غير النشط.
        resp = self._list("&search=مخازن&is_active=true")
        self.assertEqual(resp.data, [])
