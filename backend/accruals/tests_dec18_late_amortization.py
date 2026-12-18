"""إطفاء متأخر لشهر داخل فترة مقفلة (M-004).

كان ترحيل قسط شهر مقفل يُرفض، فيبقى المصروف المقدم معلّقًا للأبد ولا مسار
له. السياسة (قرار أحمد ١٨ ديسمبر): القسط يُرحّل في أول فترة مفتوحة بتاريخ
التنفيذ، ووصف القيد يبيّن الشهر الأصلي، والفترة المقفلة لا يتغير ميزانها،
وإعادة التشغيل لا ترحّل مرتين.
"""

import datetime
from decimal import Decimal

from accounting.models import JournalEntry
from accounting.services import effective_journal_lines
from accruals.models import Amortization
from accruals.services import run_amortization
from accruals.tests import AccrualsTestBase, gl_balance
from core.models import Period


def _expense_through(company, day):
    return sum(
        (
            line.debit - line.credit
            for line in effective_journal_lines(company).filter(account__code="6000", entry__entry_date__lte=day)
        ),
        Decimal("0"),
    )


class LateAmortizationTests(AccrualsTestBase):
    def _close(self, year, month):
        Period.objects.filter(
            fiscal_year__company=self.company,
            start_date=datetime.date(year, month, 1),
        ).update(is_closed=True)

    def test_closed_month_posts_catchup_in_open_period(self):
        data = self._record_prepayment(total="1200", months=12, start="2025-01-01", date="2025-01-01")
        self._close(2025, 2)
        balance_before = gl_balance(self.company, "6000")

        resp = self._amortize(data["id"], 2025, 2)
        self.assertEqual(resp.status_code, 201, resp.content)

        row = Amortization.objects.get(prepayment_id=data["id"], year=2025, month=2)
        self.assertEqual(row.period_date, datetime.date(2025, 2, 28))
        self.assertNotEqual(row.journal_entry.entry_date, datetime.date(2025, 2, 28))
        self.assertIn("إطفاء متأخر عن شهر 2025-02", row.journal_entry.description)
        self.assertEqual(gl_balance(self.company, "6000") - balance_before, Decimal("100"))

    def test_closed_period_balance_unchanged(self):
        data = self._record_prepayment(total="1200", months=12, start="2025-01-01", date="2025-01-01")
        self._close(2025, 2)
        before = _expense_through(self.company, datetime.date(2025, 2, 28))
        resp = self._amortize(data["id"], 2025, 2)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(before, _expense_through(self.company, datetime.date(2025, 2, 28)))

    def test_rerun_is_idempotent(self):
        data = self._record_prepayment(total="1200", months=12, start="2025-01-01", date="2025-01-01")
        self._close(2025, 2)
        first = self._amortize(data["id"], 2025, 2)
        self.assertEqual(first.status_code, 201, first.content)
        second = self._amortize(data["id"], 2025, 2)
        self.assertEqual(second.status_code, 400, second.content)
        self.assertEqual(Amortization.objects.filter(prepayment_id=data["id"], year=2025, month=2).count(), 1)
        self.assertEqual(JournalEntry.objects.filter(source_type="prepayment_amortization").count(), 1)

    def test_bulk_run_uses_catchup_too(self):
        data = self._record_prepayment(total="1200", months=12, start="2025-01-01", date="2025-01-01")
        self._close(2025, 2)
        result = run_amortization(self.company, 2025, 2, user=self.user)
        self.assertEqual(result["prepayments_posted"], 1)
        self.assertEqual(result["errors"], [])
        row = Amortization.objects.get(prepayment_id=data["id"], year=2025, month=2)
        self.assertIn("إطفاء متأخر", row.journal_entry.description)
