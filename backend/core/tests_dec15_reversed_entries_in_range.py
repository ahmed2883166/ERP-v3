"""قيود السنة المالية: القيد المعكوس يبقى داخل مداه فيحرّك حراس الحذف والتضييق.

الاتفاق المرجعي (accounting/services.py: EFFECTIVE_STATUSES): القيد
المعكوس يبقى في تاريخه وقيد العكس يلغيه. فسنة مالية بها قيود معكوسة
داخلها ليست فارغة: حذفها يترك تلك القيود بلا فترة، وتضييق حدودها
يخرجها من أي فترة تغطيها. قبل هذا الاختبار كان حارسا الحذف وتعديل
الحدود يقرآن POSTED وحدهما، فيمرّان على سنة مليئة بقيود معكوسة.
"""

import datetime

from django.test import TestCase

from accounting.models import JournalEntry
from core.services import (
    create_fiscal_year,
    fiscal_year_date_change_blockers,
    fiscal_year_delete_blockers,
)
from purchasing.tests import make_company


class ReversedEntriesInFiscalYearTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()
        cls.fy = create_fiscal_year(cls.company, 2025)

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.fy.refresh_from_db()

    def _entry(self, day, status):
        return JournalEntry.objects.create(
            company=self.company,
            branch=self.branch,
            number=f"JE-{day}-{status}",
            entry_date=day,
            status=status,
            description="قيد اختبار",
        )

    def test_reversed_entry_blocks_deleting_the_year(self):
        self._entry(datetime.date(2025, 3, 10), JournalEntry.Status.REVERSED)
        blockers = fiscal_year_delete_blockers(self.fy)
        self.assertTrue(blockers, "السنة بها قيد معكوس داخلها ولا يجب أن تُحذف بصمت.")
        self.assertIn("1", " ".join(blockers))

    def test_draft_entry_alone_does_not_block_deleting_the_year(self):
        self._entry(datetime.date(2025, 3, 10), JournalEntry.Status.DRAFT)
        self.assertEqual(fiscal_year_delete_blockers(self.fy), [])

    def test_reversed_entry_blocks_narrowing_the_year_bounds(self):
        self._entry(datetime.date(2025, 1, 15), JournalEntry.Status.REVERSED)
        blockers = fiscal_year_date_change_blockers(self.fy, datetime.date(2025, 2, 1), datetime.date(2025, 12, 31))
        self.assertTrue(blockers, "تضييق السنة يُخرج القيد المعكوس من أي فترة تغطيها.")
