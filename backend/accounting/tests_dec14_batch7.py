"""دفعة 14 ديسمبر — 7 (محاسبة): عكس قيد بعد إقفال فترته.

38. عكس قيد بتاريخ الأصل كان يُرفض بعد إقفال الفترة («الفترة مقفلة») فيستحيل
    عكس مستند قديم أو تصحيحه. القاعدة الآن: العكس يُؤرَّخ في أول يوم مفتوح
    (اليوم) بدل تاريخ الأصل، وتاريخ الأصل يبقى على المستند نفسه.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import JournalEntry
from accounting.services import get_account, post_journal, reverse_journal
from core.services import create_fiscal_year
from retail.tests import make_company


class ReverseAfterPeriodCloseTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.fy = create_fiscal_year(self.company, 2024)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.entry = post_journal(
            company=self.company,
            entry_date=datetime.date(2024, 3, 15),
            description="قيد مارس قبل الإقفال",
            lines=[
                {"account": get_account(self.company, "1000"), "debit": Decimal("500"), "credit": Decimal("0")},
                {"account": get_account(self.company, "4000"), "debit": Decimal("0"), "credit": Decimal("500")},
            ],
            created_by=self.user,
            confirm_negative_treasury=True,
        )
        period = self.fy.periods.get(start_date=datetime.date(2024, 3, 1))
        resp = self.client.post(f"/api/core/periods/{period.pk}/close/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_reverse_after_close_is_dated_today_not_original(self):
        reversal = reverse_journal(self.entry, created_by=self.user)
        self.assertEqual(reversal.status, JournalEntry.Status.POSTED)
        self.assertEqual(reversal.entry_date, datetime.date.today())
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.status, JournalEntry.Status.REVERSED)

    def test_reverse_through_api_after_close(self):
        resp = self.client.post(f"/api/accounting/journals/{self.entry.pk}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["entry_date"], str(datetime.date.today()))

    def test_explicit_different_date_still_honoured(self):
        # تاريخ صريح مختلف عن الأصل (مثل إعادة فتح سنة) لا يُستبدل باليوم؛
        # هنا تاريخ داخل فترة مقفلة فيبقى مرفوضًا بلا تغيير سلوك.
        with self.assertRaises(ValueError):
            reverse_journal(self.entry, created_by=self.user, entry_date=datetime.date(2024, 3, 20))
