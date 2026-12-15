"""الإجازة بدون راتب: الأساسي يتوقف والبنود المسموح بها تستمر.

السلوك مطبَّق في calculate_payroll_cycle (pay_during_unpaid_leave)،
لكن بلا اختبار يثبته: موظف في إجازة بدون راتب الشهر كله — الأساسي صفر،
وبند استحقاق مسموح بصرفه أثناء الإجازة (بدل سكن/انتقال مثلًا) يُصرف
كاملًا، وبند استحقاق غير مسموح يُصفَّر.
"""

import datetime
from decimal import Decimal

from accounting.services import get_account
from hr.models import Employee, EmployeeComponent, LeaveRequest, PayrollComponent, PayrollResult
from hr.services import calculate_payroll_cycle
from hr.tests import HrTestBase


class UnpaidLeaveComponentTests(HrTestBase):
    def _component(self, code, name, value, *, pay_during_unpaid_leave):
        return PayrollComponent.objects.create(
            company=self.company,
            code=code,
            name_ar=name,
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.FIXED,
            default_value=Decimal(value),
            expense_account=get_account(self.company, "6200"),
            pay_during_unpaid_leave=pay_during_unpaid_leave,
        )

    def _unpaid_whole_month(self, employee):
        LeaveRequest.objects.create(
            employee=employee,
            kind=LeaveRequest.Kind.UNPAID,
            start_date=datetime.date(2027, 1, 1),
            end_date=datetime.date(2027, 1, 31),
            days=Decimal("31"),
            status=LeaveRequest.Status.APPROVED,
        )
        employee.status = Employee.Status.UNPAID_LEAVE
        employee.save(update_fields=["status"])

    def test_allowed_component_is_paid_while_basic_stops(self):
        employee = self._employee(code="E950", basic="30000", insured=False, insurance_wage="0")
        kept = self._component("HOUSING", "بدل سكن", "2000", pay_during_unpaid_leave=True)
        stopped = self._component("TRANSPORT-X", "بدل انتقال", "750", pay_during_unpaid_leave=False)
        EmployeeComponent.objects.create(
            employee=employee, component=kept, value=Decimal("2000"), effective_from=employee.hire_date
        )
        EmployeeComponent.objects.create(
            employee=employee, component=stopped, value=Decimal("750"), effective_from=employee.hire_date
        )
        self._unpaid_whole_month(employee)

        cycle_id = self._cycle()
        calculate_payroll_cycle(cycle_id, actor=self.user)

        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
        amounts = {line.code_snapshot: line.amount for line in result.lines.all()}
        self.assertEqual(amounts.get("BASIC"), Decimal("0.00"), amounts)
        self.assertEqual(amounts.get("HOUSING"), Decimal("2000.00"), amounts)
        # البند غير المسموح لا يُصرف أصلًا: لا سطر له في النتيجة.
        self.assertNotIn("TRANSPORT-X", amounts)
        self.assertEqual(result.net_pay, Decimal("2000.00"))
