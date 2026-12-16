"""فلتر مصدر القيد: قيود كل وحدة وحدها (مبيعات/مشتريات/مرتبات/…)."""

import datetime

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.tests import make_company


class JournalSourceFilterTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        today = datetime.date.today()
        for source in ("sales_invoice", "purchase_invoice", "payroll_cycle", "legacy_custom_source"):
            JournalEntry.objects.create(
                company=self.company,
                entry_date=today,
                description=f"قيد {source}",
                status=JournalEntry.Status.POSTED,
                source_type=source,
            )

    def _sources(self, query=""):
        response = self.client.get(f"/api/accounting/journals/?company={self.company.pk}{query}")
        self.assertEqual(response.status_code, 200, response.content)
        rows = response.data["results"] if isinstance(response.data, dict) else response.data
        return {row["source_type"] for row in rows}

    def test_group_filter_returns_only_that_module(self):
        self.assertEqual(self._sources("&source_group=sales"), {"sales_invoice"})
        self.assertEqual(self._sources("&source_group=purchases"), {"purchase_invoice"})
        self.assertEqual(self._sources("&source_group=payroll"), {"payroll_cycle"})

    def test_unmapped_source_stays_visible_under_other(self):
        self.assertEqual(self._sources("&source_group=other"), {"legacy_custom_source"})
        self.assertEqual(self._sources("&source_type=legacy_custom_source"), {"legacy_custom_source"})

    def test_source_groups_lists_only_groups_with_entries(self):
        response = self.client.get(f"/api/accounting/journals/source-groups/?company={self.company.pk}")
        self.assertEqual(response.status_code, 200, response.content)
        groups = {row["key"]: row["count"] for row in response.data["groups"]}
        self.assertEqual(groups["sales"], 1)
        self.assertEqual(groups["payroll"], 1)
        self.assertEqual(groups["other"], 1)
        self.assertNotIn("medical", groups)
        self.assertEqual(response.data["total"], 4)
