"""نطاق فحص الإجازة بدون راتب في احتساب دورة المرتبات.

السيناريو: الموظف عنده طلب إجازة بدون راتب معتمد في شهر سابق، وحالته
الحالية «إجازة بدون راتب»، ومفيش طلب إجازة بيغطي دورة المرتبات الحالية.

الحالة الحالية سارية على الدورة، فالراتب الأساسي يجب أن يكون صفرًا.
لو الاحتساب صرف الراتب كاملًا، يبقى الفحص اتحسب على تاريخ الموظف كله
بدل فترة الدورة.
"""

import datetime
from decimal import Decimal

from hr.models import Employee, LeaveRequest, PayrollResult
from hr.services import calculate_payroll_cycle
from hr.tests import HrTestBase


class UnpaidLeaveScopeTests(HrTestBase):
    def _approved_unpaid(self, employee, start, end):
        return LeaveRequest.objects.create(
            employee=employee,
            kind=LeaveRequest.Kind.UNPAID,
            start_date=start,
            end_date=end,
            days=Decimal((end - start).days + 1),
            status=LeaveRequest.Status.APPROVED,
        )

    def _basic_line(self, cycle_id, employee):
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
        return result.lines.get(code_snapshot="BASIC")

    def test_historical_request_does_not_override_current_unpaid_status(self):
        employee = self._employee(code="E900", basic="30000", insured=False, insurance_wage="0")
        # طلب معتمد في نوفمبر 2026 — لا يغطي دورة يناير 2027 إطلاقًا.
        self._approved_unpaid(employee, datetime.date(2026, 11, 1), datetime.date(2026, 11, 30))
        # الحالة الحالية: إجازة بدون راتب، ولا طلب يغطي الدورة الحالية.
        employee.status = Employee.Status.UNPAID_LEAVE
        employee.save(update_fields=["status"])

        cycle_id = self._cycle()
        calculate_payroll_cycle(cycle_id, actor=self.user)

        basic = self._basic_line(cycle_id, employee)
        self.assertEqual(
            basic.amount,
            Decimal("0.00"),
            f"الراتب الأساسي اتصرف {basic.amount} رغم أن الموظف في إجازة بدون راتب "
            f"طول دورة يناير 2027؛ الفحص التقط طلبًا تاريخيًا (نوفمبر 2026) بدل فترة الدورة.",
        )

    def test_unpaid_leave_inside_period_still_prorates(self):
        # ضبط للسلوك الصحيح القائم: إجازة بدون راتب داخل الدورة بتروّق الراتب.
        employee = self._employee(code="E901", basic="30000", insured=False, insurance_wage="0")
        self._approved_unpaid(employee, datetime.date(2027, 1, 10), datetime.date(2027, 1, 14))

        cycle_id = self._cycle()
        calculate_payroll_cycle(cycle_id, actor=self.user)

        basic = self._basic_line(cycle_id, employee)
        # 30 يومًا أساس - 5 أيام إجازة بدون راتب = 25 يومًا.
        self.assertEqual(basic.amount, Decimal("25000.0000"))
        self.assertEqual(basic.calculation_snapshot["payable_days"], "25")

    def test_returned_from_leave_pays_full_salary(self):
        # ضبط للاتجاه المعاكس: طلب قديم معتمد، والحالة الحالية نشط، ومفيش
        # إجازة في الدورة — الراتب كامل. الإصلاح مايمنعش راتب العائد.
        employee = self._employee(code="E902", basic="30000", insured=False, insurance_wage="0")
        self._approved_unpaid(employee, datetime.date(2026, 11, 1), datetime.date(2026, 11, 30))

        cycle_id = self._cycle()
        calculate_payroll_cycle(cycle_id, actor=self.user)

        basic = self._basic_line(cycle_id, employee)
        self.assertEqual(basic.amount, Decimal("30000.0000"))
        self.assertEqual(basic.calculation_snapshot["payable_days"], "30")
