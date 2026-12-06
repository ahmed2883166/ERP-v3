"""اختبارات fixes11a — بنود 2 و5 و6.

2. رفض حسابات الإيراد والمصروف في القيد الافتتاحي العام.
5. سلسلة عكس الافتتاحي: عكس ← يجوز جديد؛ عكس العكس ← يُرفض
   الجديد لأن المحصلة قائمة (لا ازدواج).
6. إقفال سنة خسارة ثم إعادة فتح وإعادة إقفال بلا تكرار، و3200
   مدين بالخسارة مرة واحدة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.closing import close_fiscal_year, reopen_fiscal_year
from accounting.models import JournalEntry
from accounting.opening import opening_entry_status, post_opening_entry
from accounting.services import post_journal, reverse_journal, trial_balance
from accounting.tests import make_company
from core.services import create_fiscal_year

TODAY = datetime.date(2026, 1, 1)


def _opening_lines(amount="5000"):
    return [
        {"account": "1200", "debit": amount, "credit": "0"},
        {"account": "3100", "debit": "0", "credit": amount},
    ]


class Fixes11aOpeningClosingTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        create_fiscal_year(self.company, 2026)

    def _tb(self):
        return {r["code"]: Decimal(r["balance"]) for r in trial_balance(self.company)["rows"]}

    # ---------------------------------------------------------- بند 2
    def test_revenue_and_expense_accounts_rejected_in_opening(self):
        for code in ("4000", "6000"):
            with self.assertRaises(ValueError) as ctx:
                post_opening_entry(
                    self.company,
                    [
                        {"account": code, "debit": "5000", "credit": "0"},
                        {"account": "3100", "debit": "0", "credit": "5000"},
                    ],
                    TODAY,
                    user=self.user,
                )
            self.assertIn(code, str(ctx.exception))
        self.assertEqual(JournalEntry.objects.filter(company=self.company, source_type="opening_entry").count(), 0)

    # ---------------------------------------------------------- بند 5
    def test_opening_reversal_chain(self):
        entry = post_opening_entry(self.company, _opening_lines(), TODAY, user=self.user)
        self.assertEqual(self._tb()["1200"], Decimal("5000"))
        # عكس الافتتاحي: المحصلة صفر ويجوز افتتاحي جديد.
        reversal = reverse_journal(entry, created_by=self.user)
        self.assertEqual(self._tb().get("1200", Decimal("0")), Decimal("0"))
        self.assertFalse(opening_entry_status(self.company)["already_posted"])
        # عكس العكس: المحصلة تعود قائمة فيُرفض افتتاحي جديد.
        reverse_journal(reversal, created_by=self.user)
        self.assertEqual(self._tb()["1200"], Decimal("5000"))
        self.assertTrue(opening_entry_status(self.company)["already_posted"])
        with self.assertRaises(ValueError):
            post_opening_entry(self.company, _opening_lines("100"), TODAY, user=self.user)
        self.assertEqual(self._tb()["1200"], Decimal("5000"))  # لا ازدواج

    def test_new_opening_allowed_after_reversal(self):
        entry = post_opening_entry(self.company, _opening_lines(), TODAY, user=self.user)
        reverse_journal(entry, created_by=self.user)
        new_entry = post_opening_entry(self.company, _opening_lines("7000"), TODAY, user=self.user)
        self.assertEqual(new_entry.status, JournalEntry.Status.POSTED)
        self.assertEqual(self._tb()["1200"], Decimal("7000"))
        self.assertEqual(self._tb()["3100"], Decimal("-7000"))

    # ---------------------------------------------------------- بند 6
    def test_loss_year_close_reopen_reclose_no_duplication(self):
        fy = create_fiscal_year(self.company, 2024)
        june = datetime.date(2024, 6, 15)
        post_journal(
            company=self.company,
            entry_date=june,
            description="إيراد",
            lines=[
                {"account": "1000", "debit": Decimal("200000")},
                {"account": "4000", "credit": Decimal("200000")},
            ],
        )
        post_journal(
            company=self.company,
            entry_date=june,
            description="مصروف",
            lines=[
                {"account": "6000", "debit": Decimal("500000")},
                {"account": "1000", "credit": Decimal("500000")},
            ],
            confirm_negative_treasury=True,
        )
        # خسارة 300,000: 3200 مدين بها مرة واحدة، P&L مصفّرة.
        fy, _ = close_fiscal_year(self.company, fy, user=self.user)
        tb = self._tb()
        self.assertEqual(tb.get("3200"), Decimal("300000"))
        self.assertEqual(tb.get("4000", Decimal("0")), Decimal("0"))
        self.assertEqual(tb.get("6000", Decimal("0")), Decimal("0"))
        # إعادة الفتح: النتيجة تعود و3200 يصفّر.
        fy = reopen_fiscal_year(self.company, fy, user=self.user)
        tb = self._tb()
        self.assertEqual(tb.get("3200", Decimal("0")), Decimal("0"))
        self.assertEqual(tb.get("4000"), Decimal("-200000"))
        self.assertEqual(tb.get("6000"), Decimal("500000"))
        # إعادة الإقفال: الخسارة في 3200 مرة واحدة لا مرتين.
        fy, _ = close_fiscal_year(self.company, fy, user=self.user)
        tb = self._tb()
        self.assertEqual(tb.get("3200"), Decimal("300000"))
        self.assertEqual(tb.get("4000", Decimal("0")), Decimal("0"))
        self.assertEqual(tb.get("6000", Decimal("0")), Decimal("0"))
