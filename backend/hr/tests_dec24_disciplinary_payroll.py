"""خصم الجزاء ينزل استقطاعًا في مرتب شهره تلقائيًا.

- جزاء نوعه «خصم» بمبلغ وتاريخ داخل فترة الدورة: سطر استقطاع في النتيجة
  ويخصم من الصافي، بلا إدخال ثانٍ في شاشة المرتب.
- إنذار/إيقاف بلا مبلغ: سجل فقط، مفيش سطر.
- جزاء خارج فترة الدورة: مفيش سطر في الدورة دي.
- حذف السطر من شاشة المرتب يُسجَّل على الجزاء (dismissed_cycle) فلا يعود
  في إعادة الاحتساب.
"""

import datetime
from decimal import Decimal

from hr.models import EmployeeDisciplinary, PayrollCycle, PayrollResult
from hr.services import calculate_payroll_cycle
from hr.tests import HrTestBase


class DisciplinaryDeductionInPayrollTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self.employee = self._employee(code="DZ1", basic="10000", insured=False, insurance_wage="0")

    def _deduction(self, day, amount="300", action="deduction"):
        return EmployeeDisciplinary.objects.create(
            employee=self.employee,
            action=action,
            action_date=day,
            description="تأخير متكرر",
            deduction_amount=Decimal(amount) if amount is not None else None,
        )

    def _result(self, cycle_id):
        return PayrollResult.objects.get(cycle_id=cycle_id, employee=self.employee)

    def test_deduction_inside_period_reduces_net_pay(self):
        cycle_id = self._cycle()
        cycle = PayrollCycle.objects.get(pk=cycle_id)
        record = self._deduction(cycle.period_start + datetime.timedelta(days=2))
        calculate_payroll_cycle(cycle_id, actor=self.user)
        result = self._result(cycle_id)
        line = result.lines.get(code_snapshot=f"DISC-{record.pk}")
        self.assertEqual(line.amount, Decimal("300.0000"))
        # الصافي = 10,000 أساسي − 300 خصم الجزاء − 812.50 ضريبة شهرية.
        # الضريبة: الموظف غير مؤمّن (تأمينات صفر) فالوعاء = الأساسي 10,000 →
        # سنوي (120,000 − إعفاء 20,000 = 100,000) → 9,750 سنويًا ÷ 12 = 812.50.
        self.assertEqual(result.net_pay, Decimal("8887.5000"))

    def test_warning_without_amount_is_record_only(self):
        cycle_id = self._cycle()
        cycle = PayrollCycle.objects.get(pk=cycle_id)
        record = self._deduction(cycle.period_start + datetime.timedelta(days=1), amount=None, action="warning")
        calculate_payroll_cycle(cycle_id, actor=self.user)
        result = self._result(cycle_id)
        self.assertFalse(result.lines.filter(code_snapshot=f"DISC-{record.pk}").exists())
        # 9,187.50 = 10,000 أساسي − 812.50 ضريبة شهرية (غير مؤمّن، الوعاء
        # 10,000 → 9,750 سنويًا ÷ 12)، بلا خصم جزاء.
        self.assertEqual(result.net_pay, Decimal("9187.5000"))

    def test_deduction_outside_period_is_ignored(self):
        cycle_id = self._cycle()
        cycle = PayrollCycle.objects.get(pk=cycle_id)
        record = self._deduction(cycle.period_end + datetime.timedelta(days=1))
        calculate_payroll_cycle(cycle_id, actor=self.user)
        result = self._result(cycle_id)
        self.assertFalse(result.lines.filter(code_snapshot=f"DISC-{record.pk}").exists())

    def test_dismissed_cycle_keeps_the_line_out(self):
        cycle_id = self._cycle()
        cycle = PayrollCycle.objects.get(pk=cycle_id)
        record = self._deduction(cycle.period_start + datetime.timedelta(days=2))
        record.dismissed_cycle = cycle
        record.save(update_fields=("dismissed_cycle",))
        calculate_payroll_cycle(cycle_id, actor=self.user)
        result = self._result(cycle_id)
        self.assertFalse(result.lines.filter(code_snapshot=f"DISC-{record.pk}").exists())
        # 9,187.50 = 10,000 أساسي − 812.50 ضريبة شهرية (غير مؤمّن، الوعاء
        # 10,000 → 9,750 سنويًا ÷ 12)، بلا خصم جزاء.
        self.assertEqual(result.net_pay, Decimal("9187.5000"))

    def test_recalculation_does_not_duplicate_the_deduction(self):
        cycle_id = self._cycle()
        cycle = PayrollCycle.objects.get(pk=cycle_id)
        record = self._deduction(cycle.period_start + datetime.timedelta(days=2))
        calculate_payroll_cycle(cycle_id, actor=self.user)
        calculate_payroll_cycle(cycle_id, actor=self.user)
        result = self._result(cycle_id)
        self.assertEqual(result.lines.filter(code_snapshot=f"DISC-{record.pk}").count(), 1)
        # 8,887.50 = 10,000 أساسي − 300 خصم الجزاء − 812.50 ضريبة شهرية
        # (غير مؤمّن، الوعاء 10,000 → 9,750 سنويًا ÷ 12). إعادة الاحتساب
        # لا تكرر الخصم ولا الضريبة.
        self.assertEqual(result.net_pay, Decimal("8887.5000"))
