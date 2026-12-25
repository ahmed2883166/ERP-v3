"""بند ١٣ — استبدال شركة بنسخة أقدم كان ينهار إذا فيها قيد عكس.

`JournalEntry.reversal_of` مفتاح أجنبي على نفسه بـ`PROTECT`، فحذف بيانات
الشركة قبل الاستبدال يرمي `ProtectedError` ويتوقف الاسترجاع كله. الحل: فك
الربط قبل الحذف (القيدان محذوفان بعده على أي حال).
"""

import datetime

from django.test import TestCase

from accounting.models import JournalEntry
from accounting.services import post_journal, reverse_journal
from accounting.tests import make_company
from backup.company_restore import _delete_company_data


class RestoreWithReversalEntryTests(TestCase):
    def test_delete_company_data_survives_a_reversal_entry(self):
        company, user = make_company()
        entry = post_journal(
            company=company,
            entry_date=datetime.date(2026, 6, 15),
            description="قيد اختبار عكس",
            lines=[
                {"account": "1000", "debit": 100, "credit": 0},
                {"account": "4000", "debit": 0, "credit": 100},
            ],
            created_by=user,
        )
        reverse_journal(entry, created_by=user)
        self.assertTrue(
            JournalEntry.objects.filter(company=company, reversal_of__isnull=False).exists(),
            "قيد العكس لم يُنشأ — التست لا يغطي الحالة",
        )
        # بلا الإصلاح: ProtectedError هنا.
        _delete_company_data(company)
        self.assertFalse(JournalEntry.objects.filter(company=company).exists())
