"""بند ٦: قائمة فئات الأصول كانت تكتب/تقفل عند كل قراءة.

seed_asset_categories كانت تنفّذ select_for_update على صف الشركة وسبعة
get_or_create في كل GET للقائمة. الآن تخرج باستعلام واحد إن كانت الفئات
موجودة، فمسار القراءة قراءة.
"""

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from assets.models import AssetCategory
from assets.services import DEFAULT_CATEGORIES
from core.tests_branch_scoping import make_company

URL = "/api/assets/categories/"


class AssetCategoryReadDoesNotWriteTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_first_read_seeds_and_second_read_only_reads(self):
        first = self.client.get(URL, {"company": self.company.pk})
        self.assertEqual(first.status_code, 200, first.content)
        self.assertEqual(AssetCategory.objects.filter(company=self.company).count(), len(DEFAULT_CATEGORIES))
        with CaptureQueriesContext(connection) as ctx:
            second = self.client.get(URL, {"company": self.company.pk})
        self.assertEqual(second.status_code, 200, second.content)
        writes = [
            query["sql"]
            for query in ctx.captured_queries
            if query["sql"].lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))
            or "FOR UPDATE" in query["sql"].upper()
        ]
        self.assertEqual(writes, [])
