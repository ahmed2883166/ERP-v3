"""قسط عُكس بعد إقفال شهره: مبلغه يُستهلك في أول فترة مفتوحة (بند ٢٥).

العيب: مصروف مقدم ١٬٢٠٠ على ١٢ شهرًا (١٠٠ شهريًا)، قسط ديسمبر ٢٠٢٥
يُستهلك ثم يُعكس في يناير ٢٠٢٦ (شهره مقفل). الشهر كان يُستبعد من
المستحق حتى لا يحبس إقفال السنة، ولا مسار لإعادة ترحيله لأن شهره مقفل —
فيبقى ١٠٠ معلقًا على 1300 بلا مخرج، والمقدم يبقى نشطًا للأبد.

الآن: القسط يظهر في «مستحق الاستهلاك» كاسترداد (recovery)، وإعادة
ترحيله تُؤرَّخ في أول فترة مفتوحة، فيُقفل 1300 بالكامل ويُكتمل المقدم.
"""

import datetime
from decimal import Decimal

from accruals.models import Prepayment
from core.models import FiscalYear, Period
from accruals.services import amortize_prepayment, due_prepayment_amortization, reverse_amortization

from .tests import AccrualsTestBase, gl_balance


class ReversedAmortizationRecoveryTests(AccrualsTestBase):
    def _periods(self):
        for year in (2025, 2026):
            fiscal_year, _ = FiscalYear.objects.get_or_create(
                company=self.company,
                name=str(year),
                defaults={"start_date": datetime.date(year, 1, 1), "end_date": datetime.date(year, 12, 31)},
            )
            for month in range(1, 13):
                start = datetime.date(year, month, 1)
                end = datetime.date(year + (month == 12), month % 12 + 1, 1) - datetime.timedelta(days=1)
                Period.objects.get_or_create(
                    fiscal_year=fiscal_year,
                    name=f"{year}-{month:02d}",
                    defaults={"start_date": start, "end_date": end},
                )

    def _close_december(self):
        Period.objects.filter(fiscal_year__company=self.company, start_date=datetime.date(2025, 12, 1)).update(
            is_closed=True
        )

    def _prepayment(self):
        return Prepayment.objects.create(
            company=self.company,
            description="تأمين 2025",
            branch=self.company.branches.filter(is_main=True).first(),
            expense_account=self.exp6000,
            treasury_account=self.cash,
            total_amount=Decimal("1200"),
            months=12,
            start_month=datetime.date(2025, 1, 1),
            record_date=datetime.date(2025, 1, 1),
            created_by=self.user,
        )

    def _reverse_december_in_january(self, prep):
        december = amortize_prepayment(prep, 2025, 12, created_by=self.user)
        self._close_december()
        reverse_amortization(december.pk, actor=self.user, reversal_date=datetime.date(2026, 1, 5))
        return december

    def test_reversed_month_is_reported_as_recoverable(self):
        self._periods()
        prep = self._prepayment()
        self._reverse_december_in_january(prep)

        rows = [
            r
            for r in due_prepayment_amortization(self.company, datetime.date(2026, 12, 31))
            if r["prepayment_id"] == prep.pk
        ]
        self.assertEqual(len(rows), 1)
        row = rows[0]
        # لا يُطالب به إقفال السنة (AST-13 كما هو) لكنه ظاهر كاسترداد.
        self.assertEqual(row["months"], 11)
        self.assertEqual(row["recovery_months"], 1)
        self.assertEqual(row["recovery_amount"], Decimal("100.00"))

    def test_recovery_posting_clears_the_stuck_balance(self):
        self._periods()
        prep = self._prepayment()
        self._reverse_december_in_january(prep)
        self.assertEqual(gl_balance(self.company, "1300"), Decimal("0.00"))

        # كل أقساط ٢٠٢٥ المستحقة + قسط ديسمبر المسترد.
        for month in range(1, 12):
            amortize_prepayment(prep, 2025, month, created_by=self.user)
        recovery = amortize_prepayment(prep, 2025, 12, created_by=self.user)

        # قيد الاسترداد في أول فترة مفتوحة، لا في شهره المقفل.
        self.assertGreater(recovery.period_date, datetime.date(2025, 12, 31))
        prep.refresh_from_db()
        self.assertEqual(gl_balance(self.company, "1300"), Decimal("-1200.00"), "1300 يتقفل بالكامل بلا ١٠٠ معلقة")
        self.assertEqual(prep.remaining_balance, Decimal("0.00"))
        self.assertEqual(prep.status, Prepayment.Status.COMPLETED)

    def test_closed_month_without_reversal_is_still_refused(self):
        self._periods()
        prep = self._prepayment()
        self._close_december()
        # شهر مقفل بلا عكس: مرفوض كما كان (M-004).
        with self.assertRaisesMessage(Exception, "فترة محاسبية مقفلة"):
            amortize_prepayment(prep, 2025, 12, created_by=self.user)
