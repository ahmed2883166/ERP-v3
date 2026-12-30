"""بند ١٦ (مسح الموديولات): توثيق تاريخ قيد العكس يطابق الكود.

الـdocstring كان يقول «بلا تاريخ صريح: تاريخ القيد الأصلي»، والكود يرخّص
العكس بيوم العكس الفعلي (سياسة L-003). التست يثبّت السلوك الموثَّق الآن.
"""

import datetime

from core.clock import today as clock_today

from .tests import AccrualTests


class ReversalDateMatchesDocumentationTests(AccrualTests):
    def test_reversal_without_explicit_date_lands_on_the_reversal_day(self):
        data = self._record_accrual(date="2025-01-10")
        resp = self.client.post(f"/api/accruals/accruals/{data['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        from accounting.models import JournalEntry
        from accruals.models import Accrual

        accrual = Accrual.objects.get(pk=data["id"])
        reversal = JournalEntry.objects.get(reversal_of=accrual.record_journal)
        self.assertEqual(reversal.entry_date, clock_today(), "العكس بيوم العكس لا بتاريخ القيد الأصلي")
        self.assertNotEqual(reversal.entry_date, datetime.date(2025, 1, 10))
