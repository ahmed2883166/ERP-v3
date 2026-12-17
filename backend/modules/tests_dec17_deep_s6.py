"""بند ٤: شاشة الموديولات المتاحة كانت ٩٠ استعلامًا ل٣٩ موديولًا.

السبب: استعلامُ تفعيلٍ لكل موديول، وحسابُ أنشطة الشركة لكل موديول عند
تصفية بنود القوائم. الإصلاح: مجموعة المفعّل وأنشطة الشركة تُحسب مرة واحدة
للقائمة كلها.
"""

from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.db import connection
from rest_framework.test import APIClient

from core.tests_branch_scoping import make_company
from modules.models import Module

URL = "/api/modules/available/"


class AvailableModulesQueryCountTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_available_modules_query_count_is_bounded(self):
        modules = Module.objects.filter(is_available=True).count()
        self.assertGreater(modules, 10)
        with CaptureQueriesContext(connection) as ctx:
            response = self.client.get(URL, {"company": self.company.pk})
        self.assertEqual(response.status_code, 200, response.content)
        # قبل الإصلاح: ~٢ استعلام لكل موديول (٩٠ ل٣٩). بعده: عدد ثابت.
        self.assertLessEqual(len(ctx.captured_queries), 15, len(ctx.captured_queries))
        rows = response.data if isinstance(response.data, list) else response.data.get("results", [])
        self.assertEqual(len(rows), modules)
        active = [row for row in rows if row["is_active"]]
        self.assertTrue(active)
        self.assertTrue(all(isinstance(row["is_active"], bool) for row in rows))
