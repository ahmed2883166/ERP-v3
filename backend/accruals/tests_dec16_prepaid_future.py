"""استهلاك مصروف مقدم لشهر مستقبلي — بند ٦/١٣ من تقرير ١٦/١٢/٢٠٢٦.

كان استهلاك شهر مستقبلي يُرحّل قيدًا بتاريخ لم يأتِ بعد ويخفض المتبقي
قبل أوانه. القرار: الاستهلاك يتم في شهر استهلاكه — الشهر المستقبلي
مرفوض برسالة واضحة، وشهر التشغيل الحالي يبقى مسموحًا (تاريخ قيده آخر
يوم في الشهر، فهو استحقاق شهره لا المستقبل).
"""

import calendar
import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError

from accounting.models import JournalEntry
from accruals.models import Amortization
from accruals.services import amortize_prepayment, record_prepayment, run_amortization
from accruals.tests import AccrualsTestBase


def _next_month(day):
    return (day.year + 1, 1) if day.month == 12 else (day.year, day.month + 1)


class FutureMonthAmortizationTests(AccrualsTestBase):
    def setUp(self):
        super().setUp()
        self.today = datetime.date.today()
        self.prep = record_prepayment(
            company=self.company,
            expense_account=self.exp6000,
            total_amount=Decimal("12000"),
            months=12,
            start_month=self.today.replace(day=1),
            description="تأمين سنة",
            treasury_account=self.cash,
            record_date=self.today,
            created_by=self.user,
        )

    def _amortization_entries(self):
        return JournalEntry.objects.filter(company=self.company, source_type="prepayment_amortization").count()

    def test_future_month_is_refused(self):
        year, month = _next_month(self.today)
        with self.assertRaisesMessage(ValidationError, "لم يأتِ بعد"):
            amortize_prepayment(self.prep, year, month, created_by=self.user)
        self.assertEqual(Amortization.objects.filter(prepayment=self.prep).count(), 0)
        self.assertEqual(self._amortization_entries(), 0)

    def test_run_amortization_future_month_is_refused(self):
        year, month = _next_month(self.today)
        with self.assertRaisesMessage(ValidationError, "لم يأتِ بعد"):
            run_amortization(self.company, year, month, user=self.user)
        self.assertEqual(Amortization.objects.filter(prepayment=self.prep).count(), 0)

    def test_current_month_is_posted_on_its_month_end(self):
        row = amortize_prepayment(self.prep, self.today.year, self.today.month, created_by=self.user)
        last_day = calendar.monthrange(self.today.year, self.today.month)[1]
        self.assertEqual(row.period_date, datetime.date(self.today.year, self.today.month, last_day))
        self.assertEqual(row.amount, Decimal("1000.00"))
        self.assertEqual(self._amortization_entries(), 1)
