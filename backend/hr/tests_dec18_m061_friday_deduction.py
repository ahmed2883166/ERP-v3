"""بند M-061 (مراجعة 18/12) — خصم الغياب وبدون راتب كان يشمل الجمعة.


يوم الراحة الأسبوعي (الجمعة) والعطلة المسجلة لا يُخصمان من الرصيد، لكن خصم
الغياب والإجازة بدون راتب كان يعدّهما يومَي عمل: إجازة 7 أيام فيها جمعة
كانت تخصم 7 أيام، وغياب مسجل يوم جمعة يخصم يومًا كاملًا. الآن الخصم على
أيام العمل وحدها، ويُستثنى من ذلك موظف له حضور جمعة مسجل في نفس الدورة
(يعمل الجمعة فعلًا) فغيابه فيها يُخصم كأي يوم.
"""

import datetime
from decimal import Decimal

from hr.models import AttendanceRecord, EmployeeComponent, LeaveRequest, PayrollComponent, PayrollResult
from hr.services import calculate_payroll_cycle
from hr.tests import HrTestBase

JAN_2027 = (datetime.date(2027, 1, 1), datetime.date(2027, 1, 31))
FRIDAY = datetime.date(2027, 1, 8)


class FridayDeductionTests(HrTestBase):
    def _employee_9000(self, code="E-FRI"):
        return self._employee(code=code, basic="9000", insured=False, insurance_wage="0")

    def _basic_amount(self, cycle_id, employee):
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
        return result.lines.get(code_snapshot="BASIC").amount

    def _run(self, employee):
        cycle_id = self._cycle(period=JAN_2027)
        calculate_payroll_cycle(cycle_id, actor=self.user)
        return self._basic_amount(cycle_id, employee)

    def test_unpaid_leave_span_does_not_deduct_fridays(self):
        employee = self._employee_9000()
        # الأحد 3 يناير ← السبت 9 يناير: 7 أيام تقويمية فيها الجمعة 8.
        LeaveRequest.objects.create(
            employee=employee,
            kind=LeaveRequest.Kind.UNPAID,
            start_date=datetime.date(2027, 1, 3),
            end_date=datetime.date(2027, 1, 9),
            days=Decimal("6"),
            status=LeaveRequest.Status.APPROVED,
        )
        # 6 أيام عمل × 300 = 1,800 خصمًا، لا 7 × 300.
        self.assertEqual(self._run(employee), Decimal("7200.00"))

    def test_absent_on_a_rest_day_is_not_deducted(self):
        employee = self._employee_9000()
        AttendanceRecord.objects.create(
            employee=employee,
            work_date=FRIDAY,
            status=AttendanceRecord.Status.ABSENT,
            worked_hours=Decimal("0"),
        )
        self.assertEqual(self._run(employee), Decimal("9000.00"))

    def test_absent_on_friday_is_deducted_when_the_employee_works_fridays(self):
        employee = self._employee_9000()
        AttendanceRecord.objects.create(
            employee=employee,
            work_date=FRIDAY,
            status=AttendanceRecord.Status.ABSENT,
            worked_hours=Decimal("0"),
        )
        # حضور جمعة آخر في نفس الدورة = الموظف يعمل الجُمَع فعلًا.
        AttendanceRecord.objects.create(
            employee=employee,
            work_date=datetime.date(2027, 1, 15),
            status=AttendanceRecord.Status.PRESENT,
            friday_worked=True,
        )
        self.assertEqual(self._run(employee), Decimal("8700.00"))

    def test_recorded_holiday_is_not_deducted(self):
        employee = self._employee_9000()
        holiday = datetime.date(2027, 1, 7)
        AttendanceRecord.objects.create(
            employee=employee,
            work_date=holiday,
            status=AttendanceRecord.Status.HOLIDAY,
            worked_hours=Decimal("0"),
        )
        LeaveRequest.objects.create(
            employee=employee,
            kind=LeaveRequest.Kind.UNPAID,
            start_date=datetime.date(2027, 1, 3),
            end_date=datetime.date(2027, 1, 9),
            days=Decimal("5"),
            status=LeaveRequest.Status.APPROVED,
        )
        # 5 أيام عمل (بدون الجمعة والعطلة) × 300.
        self.assertEqual(self._run(employee), Decimal("7500.00"))

    def test_whole_month_unpaid_leave_with_fridays_still_stops_the_basic(self):
        employee = self._employee_9000()
        LeaveRequest.objects.create(
            employee=employee,
            kind=LeaveRequest.Kind.UNPAID,
            start_date=datetime.date(2027, 1, 1),
            end_date=datetime.date(2027, 1, 31),
            days=Decimal("26"),
            status=LeaveRequest.Status.APPROVED,
        )
        self.assertEqual(self._run(employee), Decimal("0.00"))

    def test_per_day_component_is_zero_in_a_fully_unpaid_month(self):
        # بند «حسب الأيام» معلَّم «يُصرف أثناء الإجازة بدون راتب»: أيام
        # الاستحقاق في شهر بلا أجر صفر، لا أيام الجمعة المتبقية.
        employee = self._employee_9000()
        component = PayrollComponent.objects.create(
            company=self.company,
            code="PERDAY",
            name_ar="بدل يومي",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.PER_DAY,
            default_value=Decimal("100"),
            pay_during_unpaid_leave=True,
        )
        EmployeeComponent.objects.create(
            employee=employee,
            component=component,
            value=Decimal("100"),
            effective_from=datetime.date(2026, 1, 1),
            is_active=True,
        )
        LeaveRequest.objects.create(
            employee=employee,
            kind=LeaveRequest.Kind.UNPAID,
            start_date=datetime.date(2027, 1, 1),
            end_date=datetime.date(2027, 1, 31),
            days=Decimal("26"),
            status=LeaveRequest.Status.APPROVED,
        )
        cycle_id = self._cycle(period=JAN_2027)
        calculate_payroll_cycle(cycle_id, actor=self.user)
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
        per_day = result.lines.filter(code_snapshot="PERDAY").first()
        self.assertIsNotNone(per_day)
        self.assertEqual(per_day.amount, Decimal("0.00"))
