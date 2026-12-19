"""بند M-052 (مراجعة 18/12) — مكافأة بلا فترة مستهدفة تُسحب في أي دورة تُعاد حساباتها.

دورة المكافأة (`BonusRun`) لا تحمل فترة مستهدفة، فالسطر المعتمد يُسحب في
أول احتساب يشمل الموظف. إعادة احتساب دورة **سابقة** لاعتماد المكافأة كانت
تسحبها أيضًا: مكافأة اعتُمدت في يونيو تُخصم من مرتب يناير حين يُعاد
احتسابه، فتظهر في شهر لم تُقرَّر فيه وتُقفل عليه بلا رجعة.

الآن لا تُسحب في دورة انتهت قبل تاريخ الاعتماد، وتبقى معلّقة للدورة التالية
التي تشمل الموظف.
"""

import datetime
from decimal import Decimal

from django.utils import timezone

from hr.models import BonusLine, BonusRun, PayrollComponent, PayrollResult
from hr.services import calculate_payroll_cycle
from hr.tests import HrTestBase

JAN_2027 = ("2027-01-01", "2027-01-31")


class BonusTargetPeriodTests(HrTestBase):
    def _approved_run(self, employee, approved_on):
        component = PayrollComponent.objects.create(
            company=self.company,
            code="BONUS_M052",
            name_ar="مكافأة استثنائية",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.FIXED,
        )
        run = BonusRun.objects.create(
            company=self.company,
            title="مكافأة يناير",
            component=component,
            scope=BonusRun.Scope.LIST,
            calculation=BonusRun.Calculation.FIXED,
            value=Decimal("5000"),
            status=BonusRun.Status.APPROVED,
            created_by=self.user,
            approved_by=self.approver,
            approved_at=approved_on,
        )
        BonusLine.objects.create(run=run, employee=employee, amount=Decimal("5000"))
        return run

    def _amounts(self, cycle_id, employee):
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
        return {line.code_snapshot: line.amount for line in result.lines.all()}

    def test_bonus_approved_later_is_not_pulled_into_an_earlier_cycle(self):
        # دورة يناير ٢٠٢٧ تُحتسب في ديسمبر ٢٠٢٦، والمكافأة اعتُمدت بعد نهاية
        # يناير — فليست مستحقة في تلك الدورة.
        employee = self._employee(code="E951", basic="10000", insured=False, insurance_wage="0")
        run = self._approved_run(employee, timezone.now() + datetime.timedelta(days=60))
        cycle = self._cycle(period=JAN_2027)
        calculate_payroll_cycle(cycle, actor=self.user)
        self.assertNotIn("BONUS_M052", self._amounts(cycle, employee))
        # السطر ما زال معلّقًا: يُسحب في الدورة التالية المشمولة.
        self.assertIsNone(run.lines.get().included_cycle_id)

    def test_bonus_is_pulled_into_a_cycle_that_ends_after_approval(self):
        employee = self._employee(code="E952", basic="10000", insured=False, insurance_wage="0")
        run = self._approved_run(employee, timezone.now())
        cycle = self._cycle(period=JAN_2027)
        calculate_payroll_cycle(cycle, actor=self.user)
        self.assertEqual(self._amounts(cycle, employee)["BONUS_M052"], Decimal("5000.0000"))
        self.assertEqual(int(run.lines.get().included_cycle_id), int(cycle))
