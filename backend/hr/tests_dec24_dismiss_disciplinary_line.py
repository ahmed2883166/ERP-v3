"""إلغاء خصم جزاء من شاشة الدورة: يُشال من المرتب ويبقى في سجل الجزاء."""

import datetime
from decimal import Decimal

from hr.models import EmployeeDisciplinary, PayrollCycle, PayrollResult
from hr.services import calculate_payroll_cycle, dismiss_disciplinary_line
from hr.tests import HrTestBase


class DismissDisciplinaryLineTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self.employee = self._employee(code="DS1", basic="10000", insured=False, insurance_wage="0")
        self.cycle_id = self._cycle()
        self.cycle = PayrollCycle.objects.get(pk=self.cycle_id)
        self.record = EmployeeDisciplinary.objects.create(
            employee=self.employee,
            action=EmployeeDisciplinary.Action.DEDUCTION,
            action_date=self.cycle.period_start + datetime.timedelta(days=2),
            description="غياب بدون إذن",
            deduction_amount=Decimal("300"),
        )
        calculate_payroll_cycle(self.cycle_id, actor=self.user)

    def _line(self):
        return PayrollResult.objects.get(cycle_id=self.cycle_id, employee=self.employee).lines.get(
            code_snapshot=f"DISC-{self.record.pk}"
        )

    def test_dismiss_removes_line_and_restores_net(self):
        dismiss_disciplinary_line(self.cycle_id, self._line().pk, actor=self.user)
        result = PayrollResult.objects.get(cycle_id=self.cycle_id, employee=self.employee)
        self.assertFalse(result.lines.filter(code_snapshot=f"DISC-{self.record.pk}").exists())
        # 9,187.50 = 10,000 أساسي − 812.50 ضريبة شهرية (غير مؤمّن، الوعاء
        # السنوي 100,000 → 9,750 ÷ 12). إلغاء خصم الجزاء يعيد الصافي لما قبل
        # الخصم، لا إلى 10,000 كاملة: الضريبة سطر نظامي لا يُلغى.
        self.assertEqual(result.net_pay, Decimal("9187.5000"))

    def test_dismiss_keeps_the_disciplinary_record(self):
        dismiss_disciplinary_line(self.cycle_id, self._line().pk, actor=self.user)
        self.record.refresh_from_db()
        self.assertEqual(self.record.dismissed_cycle_id, self.cycle_id)
        self.assertTrue(EmployeeDisciplinary.objects.filter(pk=self.record.pk).exists())

    def test_recalculation_after_dismiss_does_not_bring_the_line_back(self):
        dismiss_disciplinary_line(self.cycle_id, self._line().pk, actor=self.user)
        calculate_payroll_cycle(self.cycle_id, actor=self.user)
        result = PayrollResult.objects.get(cycle_id=self.cycle_id, employee=self.employee)
        self.assertFalse(result.lines.filter(code_snapshot=f"DISC-{self.record.pk}").exists())
        # 9,187.50 = 10,000 أساسي − 812.50 ضريبة شهرية (غير مؤمّن، الوعاء
        # السنوي 100,000 → 9,750 ÷ 12). إلغاء خصم الجزاء يعيد الصافي لما قبل
        # الخصم، لا إلى 10,000 كاملة: الضريبة سطر نظامي لا يُلغى.
        self.assertEqual(result.net_pay, Decimal("9187.5000"))
