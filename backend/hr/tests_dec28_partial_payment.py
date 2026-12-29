"""الصرف الجزئي على دورة المرتبات: دفعات على نفس الدورة، لكل دفعة تاريخها.

قرار أحمد ٢٨/١٢/٢٠٢٦:
- أي دفعة أقل من المتبقي تُسجَّل دفعةً مستقلة بحركة خزينة واحدة على 2200،
  والدورة تبقى «مرحّلة» حتى تغطي الدفعات صافيها.
- الخدمة ترفض **الزيادة عن المتبقي** فقط، وتقبل التاريخ لكل دفعة (لا مستقبل).
- عكس الصرف يعكس الدفعات، و«إرجاع لمسودة» ممنوع ما دام فيه دفعة قائمة.
"""

import datetime
from decimal import Decimal

from core.clock import today as clock_today
from rest_framework.test import APIClient

from hr.models import PayrollCycle, PayrollCyclePayment
from hr.services import (
    pay_payroll_cycle,
    payroll_cycle_paid_total,
    payroll_cycle_remaining,
    reverse_payroll_payment,
    revert_payroll_cycle_to_draft,
)
from hr.tests import HrTestBase

JAN_2027 = ("2027-01-01", "2027-01-31")


class PartialPayrollPaymentTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self._fund()
        self.employee = self._employee(code="E-PAY", basic="10000", insured=False, insurance_wage="0")
        self.cycle_id = self._cycle(period=JAN_2027, payment="2027-02-05")
        self._run_cycle_to(self.cycle_id, "posted")
        self.cycle = PayrollCycle.objects.get(pk=self.cycle_id)

    def _pay(self, amount=None, payment_date=None):
        return pay_payroll_cycle(
            self.cycle_id,
            self.cash.pk,
            actor=self.user,
            amount=amount,
            payment_date=payment_date,
        )

    def test_partial_payment_leaves_the_cycle_posted_with_a_remaining_amount(self):
        due = payroll_cycle_remaining(self.cycle)
        self.assertGreater(due, Decimal("0"))

        result = self._pay(amount=Decimal("1000"), payment_date="2027-02-05")

        self.cycle.refresh_from_db()
        self.assertEqual(self.cycle.status, PayrollCycle.Status.POSTED)
        self.assertEqual(result["amount"], "1000.00")
        self.assertEqual(payroll_cycle_paid_total(self.cycle), Decimal("1000.00"))
        self.assertEqual(payroll_cycle_remaining(self.cycle), due - Decimal("1000.00"))
        self.assertEqual(PayrollCyclePayment.objects.filter(cycle=self.cycle).count(), 1)

    def test_paying_more_than_the_remaining_amount_is_refused(self):
        due = payroll_cycle_remaining(self.cycle)
        with self.assertRaisesMessage(Exception, "أكبر من المتبقي"):
            self._pay(amount=due + Decimal("1"))
        self.assertEqual(PayrollCyclePayment.objects.filter(cycle=self.cycle).count(), 0)

    def test_second_payment_completes_the_cycle(self):
        due = payroll_cycle_remaining(self.cycle)
        self._pay(amount=Decimal("1000"), payment_date="2027-02-05")
        remaining = payroll_cycle_remaining(self.cycle)

        self._pay(amount=remaining, payment_date="2027-02-06")

        self.cycle.refresh_from_db()
        self.assertEqual(self.cycle.status, PayrollCycle.Status.PAID)
        self.assertEqual(payroll_cycle_remaining(self.cycle), Decimal("0.00"))
        self.assertEqual(PayrollCyclePayment.objects.filter(cycle=self.cycle).count(), 2)
        self.assertEqual(payroll_cycle_paid_total(self.cycle), due)

    def test_full_first_payment_still_uses_the_single_branch_payment_path(self):
        result = self._pay()
        self.cycle.refresh_from_db()
        self.assertEqual(self.cycle.status, PayrollCycle.Status.PAID)
        self.assertEqual(result["remaining"], "0.00")
        self.assertFalse(PayrollCyclePayment.objects.filter(cycle=self.cycle).exists())

    def test_future_payment_date_is_refused(self):
        # الساعة مثبّتة في الاختبارات (TEST_TODAY) — التاريخ الحقيقي للجهاز
        # أقدم منها، فكان «المستقبل» في التست ماضيًا في البرنامج.
        future = (clock_today() + datetime.timedelta(days=3)).isoformat()
        with self.assertRaisesMessage(Exception, "في المستقبل"):
            self._pay(amount=Decimal("500"), payment_date=future)

    def test_reversing_payments_returns_the_cycle_to_posted(self):
        self._pay(amount=Decimal("1000"), payment_date="2027-02-05")
        reverse_payroll_payment(self.cycle_id, actor=self.user)

        self.cycle.refresh_from_db()
        self.assertEqual(self.cycle.status, PayrollCycle.Status.POSTED)
        self.assertEqual(payroll_cycle_paid_total(self.cycle), Decimal("0.00"))
        self.assertTrue(
            PayrollCyclePayment.objects.filter(cycle=self.cycle, reversal_transaction__isnull=False).exists()
        )

    def test_revert_to_draft_is_refused_while_a_partial_payment_stands(self):
        self._pay(amount=Decimal("1000"), payment_date="2027-02-05")
        with self.assertRaisesMessage(Exception, "اتصرف من الخزينة"):
            revert_payroll_cycle_to_draft(self.cycle_id, actor=self.user)

    def test_payment_status_endpoint_reports_due_paid_and_remaining(self):
        self._pay(amount=Decimal("1000"), payment_date="2027-02-05")
        client = APIClient()
        client.force_authenticate(user=self.user)
        response = client.get(f"/api/hr/payroll-cycles/{self.cycle_id}/payment-status/")
        self.assertEqual(response.status_code, 200, response.content[:400])
        payload = response.json()
        self.assertEqual(payload["paid"], "1000.00")
        self.assertEqual(payload["remaining"], str(payroll_cycle_remaining(self.cycle)))
        self.assertEqual(len(payload["payments"]), 1)
