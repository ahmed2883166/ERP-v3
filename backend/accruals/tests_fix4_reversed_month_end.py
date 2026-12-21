"""أصول/استحقاق 13: عكس آخر يوم في الشهر داخل الشهر لا بعده."""

import datetime
from decimal import Decimal

from accruals.models import Prepayment
from accruals.services import amortize_prepayment, due_prepayment_amortization, reverse_amortization

from .tests import AccrualsTestBase


class ReversedOnMonthEndTests(AccrualsTestBase):
    def test_reversal_on_month_end_is_not_recovery(self):
        prep = Prepayment.objects.create(
            company=self.company,
            description="تأمين",
            branch=self.company.branches.filter(is_main=True).first(),
            expense_account=self.exp6000,
            treasury_account=self.cash,
            total_amount=Decimal("1200"),
            months=12,
            start_month=datetime.date(2025, 1, 1),
            record_date=datetime.date(2025, 1, 1),
            created_by=self.user,
        )
        december = amortize_prepayment(prep, 2025, 12, created_by=self.user)
        reverse_amortization(december.pk, actor=self.user, reversal_date=datetime.date(2025, 12, 31))
        rows = [
            r
            for r in due_prepayment_amortization(self.company, datetime.date(2025, 12, 31))
            if r["prepayment_id"] == prep.pk
        ]
        self.assertEqual(len(rows), 1)
        # الشهر نفسه مستحق من جديد، لا «استرداد بعد الشهر».
        self.assertEqual(rows[0].get("recovery_months", 0), 0)
        self.assertEqual(rows[0]["months"], 12)
