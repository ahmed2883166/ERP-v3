"""حذف قيد يومية مسودة فقط؛ المرحّل يُعكس ولا يُحذف.

شاشة القيود لم تكن تعرض حذفًا أصلًا (الـViewSet كان بلا DELETE)، فمسودة
قيد — مثل مسودة قيد الإقفال — تبقى بلا مخرج من الواجهة.
"""

import datetime

from accounting.models import JournalEntry
from core.tests_branch_scoping import make_company
from django.test import TestCase
from rest_framework.test import APIClient


class DeleteDraftJournalTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _entry(self, status):
        return JournalEntry.objects.create(
            company=self.company,
            branch=self.branch,
            entry_date=datetime.date.today(),
            description="مسودة إقفال",
            status=status,
        )

    def test_delete_draft_entry(self):
        entry = self._entry(JournalEntry.Status.DRAFT)
        resp = self.client.delete(f"/api/accounting/journals/{entry.pk}/?company={self.company.pk}")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(JournalEntry.objects.filter(pk=entry.pk).exists())

    def test_delete_posted_entry_refused(self):
        entry = self._entry(JournalEntry.Status.POSTED)
        resp = self.client.delete(f"/api/accounting/journals/{entry.pk}/?company={self.company.pk}")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(JournalEntry.objects.filter(pk=entry.pk).exists())
