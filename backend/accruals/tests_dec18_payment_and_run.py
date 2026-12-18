"""دفع قبل تسجيل الاستحقاق، والتشغيل الجماعي الذي كان يسقط بنصف ترحيل.

M-003: تاريخ دفع يسبق تاريخ تسجيل الاستحقاق كان يُقبل، فيخرج نقد مقابل
التزام لم يُثبت بعد ويصير 2120 مدينًا في فترة سابقة لتسجيل المصروف.

M-002: خطأ غير متوقع في مقدم واحد كان يوقف تشغيل الاستهلاك بعد ترحيل ما
قبله (ترحيل جزئي بلا تقرير، وإعادة التشغيل تتخطى المرحّل بصمت).
"""

from decimal import Decimal
from unittest import mock

from accruals.services import run_amortization
from accruals.tests import AccrualsTestBase, gl_balance
from accruals.models import Amortization


class PayBeforeRecordDateTests(AccrualsTestBase):
    def test_payment_before_record_date_refused(self):
        data = self._record_accrual(amount="12000", date="2025-03-10", due="2025-03-31")
        resp = self._pay(data["id"], "5000", date="2025-03-01")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("يسبق تاريخ تسجيل الاستحقاق", str(resp.content, "utf-8"))
        self.assertEqual(gl_balance(self.company, "2120"), Decimal("-12000"))
        self.assertEqual(gl_balance(self.company, "1000"), Decimal("100000"))

    def test_payment_on_record_date_allowed(self):
        data = self._record_accrual(amount="12000", date="2025-03-10", due="2025-03-31")
        resp = self._pay(data["id"], "5000", date="2025-03-10")
        self.assertEqual(resp.status_code, 201, resp.content)


class AmortizationRunResilienceTests(AccrualsTestBase):
    def test_unexpected_error_in_one_prepayment_does_not_abort_run(self):
        """مقدمان: الأول يرمي خطأ غير متوقع، والثاني يجب أن يُرحَّل."""
        first = self._record_prepayment(total="1200", months=12, start="2025-01-01", date="2025-01-01")
        second = self._record_prepayment(total="2400", months=12, start="2025-01-01", date="2025-01-01")

        from accruals import services as accruals_services

        real = accruals_services.amortize_prepayment

        def fake(prepayment, year, month, **kwargs):
            if prepayment.pk == first["id"]:
                raise RuntimeError("عطل غير متوقع")
            return real(prepayment, year, month, **kwargs)

        with mock.patch.object(accruals_services, "amortize_prepayment", side_effect=fake):
            result = run_amortization(self.company, 2025, 1, user=self.user)

        self.assertEqual(result["prepayments_posted"], 1)
        self.assertEqual(len(result["errors"]), 1)
        self.assertEqual(result["errors"][0]["prepayment"], first["id"])
        self.assertIn("عطل غير متوقع", result["errors"][0]["error"])
        # الثاني رُحّل فعلًا، والأول لم يُرحَّل.
        self.assertTrue(Amortization.objects.filter(prepayment_id=second["id"], year=2025, month=1).exists())
        self.assertFalse(Amortization.objects.filter(prepayment_id=first["id"], year=2025, month=1).exists())

    def test_rerun_after_failure_posts_only_the_missing_one(self):
        first = self._record_prepayment(total="1200", months=12, start="2025-01-01", date="2025-01-01")
        self._record_prepayment(total="2400", months=12, start="2025-01-01", date="2025-01-01")

        from accruals import services as accruals_services

        real = accruals_services.amortize_prepayment

        def fake(prepayment, year, month, **kwargs):
            if prepayment.pk == first["id"]:
                raise RuntimeError("عطل غير متوقع")
            return real(prepayment, year, month, **kwargs)

        with mock.patch.object(accruals_services, "amortize_prepayment", side_effect=fake):
            run_amortization(self.company, 2025, 1, user=self.user)

        again = run_amortization(self.company, 2025, 1, user=self.user)
        self.assertEqual(again["prepayments_posted"], 1)
        self.assertEqual(again["prepayments_skipped"], 1)
        self.assertEqual(Amortization.objects.filter(year=2025, month=1).count(), 2)
