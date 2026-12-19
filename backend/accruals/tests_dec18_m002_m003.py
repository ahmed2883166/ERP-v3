"""M-002 وM-003 من مراجعة ١٨ ديسمبر.

M-002: التشغيل الجماعي للاستهلاك كان يرحّل جزءًا ثم ينهار على أول استثناء
غير متوقع، فيبقى الترحيل الجزئي بلا تقرير ولا أثر في الرد.
M-003: تاريخ تسجيل استحقاق مستقبلي، ودفع قبل تاريخ تسجيل الاستحقاق.
"""

import datetime
from decimal import Decimal
from unittest import mock

from django.core.exceptions import ValidationError
from django.utils import timezone

from accruals import services as accrual_services
from accruals.services import pay_accrual, record_accrual, run_amortization

from .tests import AccrualsTestBase


class BatchAmortizationResilienceTests(AccrualsTestBase):
    def _prepayment(self, amount="1200", months=12, start="2026-01-01", date="2026-01-01", desc="إيجار"):
        resp = self.client.post(
            "/api/accruals/prepayments/",
            {
                "expense_account": self.exp6000.pk,
                "total_amount": amount,
                "months": months,
                "start_month": start,
                "description": desc,
                "treasury_account": self.cash.pk,
                "record_date": date,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def test_batch_run_records_unexpected_failure_and_keeps_posting(self):
        """الثاني يرمي استثناءً غير متوقع: الأول يُرحَّل، الخطأ يُبلَّغ، والباقي يكمل."""
        first = self._prepayment(desc="أول")
        second = self._prepayment(desc="ثاني")
        third = self._prepayment(desc="ثالث")

        real = accrual_services.amortize_prepayment

        def flaky(prepayment, year, month, **kwargs):
            if prepayment.pk == second:
                raise RuntimeError("خلل غير متوقع في القيد")
            return real(prepayment, year, month, **kwargs)

        with mock.patch.object(accrual_services, "amortize_prepayment", side_effect=flaky):
            result = run_amortization(self.company, 2026, 1, user=self.user)

        self.assertEqual(result["prepayments_posted"], 2)
        self.assertEqual([row["prepayment"] for row in result["posted"]], [first, third])
        self.assertEqual(len(result["errors"]), 1)
        self.assertEqual(result["errors"][0]["prepayment"], second)
        self.assertIn("خلل غير متوقع", result["errors"][0]["error"])

        from accruals.models import Amortization

        self.assertTrue(Amortization.objects.filter(prepayment_id=first, year=2026, month=1).exists())
        self.assertFalse(Amortization.objects.filter(prepayment_id=second, year=2026, month=1).exists())


class FutureAndEarlyDatesTests(AccrualsTestBase):
    def test_future_accrual_record_date_refused(self):
        tomorrow = timezone.localdate() + datetime.timedelta(days=1)
        with self.assertRaises(ValidationError) as caught:
            record_accrual(
                company=self.company,
                expense_account=self.exp6000,
                amount=Decimal("1000"),
                description="مصروف مستقبلي",
                due_date=tomorrow + datetime.timedelta(days=10),
                record_date=tomorrow,
                created_by=self.user,
            )
        self.assertIn("المستقبل", str(caught.exception))

    def test_future_accrual_record_date_refused_by_api(self):
        tomorrow = timezone.localdate() + datetime.timedelta(days=1)
        resp = self.client.post(
            "/api/accruals/accruals/",
            {
                "expense_account": self.exp6000.pk,
                "amount": "1000",
                "description": "مصروف مستقبلي",
                "due_date": str(tomorrow + datetime.timedelta(days=10)),
                "record_date": str(tomorrow),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_payment_before_accrual_record_date_refused(self):
        accrual = record_accrual(
            company=self.company,
            expense_account=self.exp6000,
            amount=Decimal("1000"),
            description="إيجار",
            due_date=datetime.date(2025, 1, 31),
            record_date=datetime.date(2025, 1, 10),
            created_by=self.user,
        )
        with self.assertRaises(ValidationError) as caught:
            pay_accrual(
                accrual,
                treasury_account=self.cash,
                amount=Decimal("500"),
                payment_date=datetime.date(2025, 1, 9),
                created_by=self.user,
            )
        self.assertIn("يسبق تاريخ تسجيل الاستحقاق", str(caught.exception))
        accrual.refresh_from_db()
        self.assertEqual(accrual.remaining_balance, Decimal("1000.00"))

    def test_payment_on_record_date_allowed(self):
        accrual = record_accrual(
            company=self.company,
            expense_account=self.exp6000,
            amount=Decimal("1000"),
            description="إيجار",
            due_date=datetime.date(2025, 1, 31),
            record_date=datetime.date(2025, 1, 10),
            created_by=self.user,
        )
        payment = pay_accrual(
            accrual,
            treasury_account=self.cash,
            amount=Decimal("1000"),
            payment_date=datetime.date(2025, 1, 10),
            created_by=self.user,
        )
        self.assertEqual(payment.amount, Decimal("1000.00"))
