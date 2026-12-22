"""بند 13 — استبدال شركة فيها قيد معكوس كان ينهار بـProtectedError.

`JournalEntry.reversal_of` حماية PROTECT، وحذف بيانات الشركة القديمة قبل
الاسترجاع كان يمرّ على القيود بترتيب قد يحذف الأصل قبل قيد عكسه، فتفشل
الاستعادة كلها لأي شركة فيها قيد واحد معكوس. `_delete_company_data` تفكّ
الرابط أولًا في نفس المعاملة.
"""

import datetime
from decimal import Decimal

from django.db import transaction
from django.test import TestCase

from accounting.models import JournalEntry
from accounting.services import get_account, post_journal, reverse_journal
from backup.company_restore import _delete_company_data
from retail.tests import make_company


class DeleteCompanyDataWithReversedEntryTests(TestCase):
    def test_delete_company_data_survives_a_reversed_entry(self):
        company, branch, user = make_company()
        entry = post_journal(
            company=company,
            entry_date=datetime.date(2025, 3, 1),
            description="قيد اختبار سلسلة العكس",
            lines=[
                {"account": get_account(company, "1000"), "debit": Decimal("100")},
                {"account": get_account(company, "4100"), "credit": Decimal("100")},
            ],
            created_by=user,
        )
        reversal = reverse_journal(entry, created_by=user)
        self.assertEqual(JournalEntry.objects.filter(company=company).count(), 2)
        self.assertEqual(reversal.reversal_of_id, entry.pk)

        # الحذف الكامل (مسار الاستبدال) يجب أن يمرّ رغم وجود قيد العكس.
        with transaction.atomic():
            _delete_company_data(company)

        self.assertEqual(JournalEntry.objects.filter(company=company).count(), 0)
