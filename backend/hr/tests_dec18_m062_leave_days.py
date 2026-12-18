"""بند M-062 (مراجعة 18/12) — عدد أيام الإجازة مشتق من أيام العمل.

إجازة 30 يومًا مسجلة بـ`days=0.5` كانت تُقبل وتستهلك نصف يوم من الرصيد
بينما الموظف غائب الشهر كله وخصم المرتبات كامل. الآن العدد يُحسب على
الخادم من أيام العمل في المدة (بلا الجُمَع والعُطل المسجلة)، وأي رقم مخالف
يُرفض برسالة تحمل العدد الصحيح. نصف اليوم يبقى سجلًا بكسر 0.5 على طلب
مدته يوم واحد، وموظف له «عمل جمعة» مسجل في آخر سنة يُحسب له الجمعة يوم عمل.
"""

import datetime
from decimal import Decimal

from hr.models import AttendanceRecord, LeaveRequest
from hr.services import leave_balance
from hr.tests import HrTestBase

URL = "/api/hr/leave-requests/"
# الأحد 3 يناير 2027 ← السبت 9 يناير: 7 أيام تقويمية فيها الجمعة 8.
SUNDAY = datetime.date(2027, 1, 3)
SATURDAY = datetime.date(2027, 1, 9)


class LeaveDaysDerivationTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self.employee = self._employee(code="E-LV1", basic="9000", insured=False, insurance_wage="0")

    def _post(self, start=SUNDAY, end=SATURDAY, days=None, employee=None):
        body = {
            "employee": (employee or self.employee).pk,
            "kind": "annual",
            "start_date": str(start),
            "end_date": str(end),
        }
        if days is not None:
            body["days"] = days
        return self.client.post(URL, body, format="json")

    def _days(self, leave_id):
        return LeaveRequest.objects.get(pk=leave_id).days

    def test_days_are_derived_when_not_sent(self):
        resp = self._post()
        self.assertEqual(resp.status_code, 201, resp.content)
        # 7 أيام تقويمية بلا الجمعة = 6 أيام عمل.
        self.assertEqual(self._days(resp.data["id"]), Decimal("6.00"))

    def test_a_lower_declared_number_is_refused_with_the_right_one(self):
        resp = self._post(days="0.5")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("6", str(resp.data))
        self.assertFalse(LeaveRequest.objects.filter(employee=self.employee).exists())

    def test_the_matching_number_is_accepted(self):
        resp = self._post(days="6")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self._days(resp.data["id"]), Decimal("6.00"))

    def test_half_day_on_a_single_date_is_still_allowed(self):
        day = datetime.date(2027, 1, 4)
        resp = self._post(start=day, end=day, days="0.5")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self._days(resp.data["id"]), Decimal("0.50"))

    def test_a_span_of_rest_days_only_is_refused(self):
        friday = datetime.date(2027, 1, 8)
        resp = self._post(start=friday, end=friday, days="1")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("جُمَع", str(resp.data))

    def test_an_employee_who_works_fridays_counts_the_friday(self):
        AttendanceRecord.objects.create(
            employee=self.employee,
            work_date=datetime.date(2026, 12, 18),
            status=AttendanceRecord.Status.PRESENT,
            friday_worked=True,
        )
        resp = self._post()
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self._days(resp.data["id"]), Decimal("7.00"))

    def test_a_friday_more_than_a_year_ago_does_not_count(self):
        AttendanceRecord.objects.create(
            employee=self.employee,
            work_date=datetime.date(2025, 6, 6),
            status=AttendanceRecord.Status.PRESENT,
            friday_worked=True,
        )
        resp = self._post()
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self._days(resp.data["id"]), Decimal("6.00"))

    def test_a_recorded_holiday_inside_the_span_is_not_a_leave_day(self):
        AttendanceRecord.objects.create(
            employee=self.employee,
            work_date=datetime.date(2027, 1, 7),
            status=AttendanceRecord.Status.HOLIDAY,
        )
        resp = self._post()
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self._days(resp.data["id"]), Decimal("5.00"))

    def test_reassigning_the_leave_to_another_employee_recomputes_days(self):
        other = self._employee(code="E-LV2", basic="9000", insured=False, insurance_wage="0")
        AttendanceRecord.objects.create(
            employee=other,
            work_date=datetime.date(2026, 12, 18),
            status=AttendanceRecord.Status.PRESENT,
            friday_worked=True,
        )
        resp = self._post()
        self.assertEqual(resp.status_code, 201, resp.content)
        leave_id = resp.data["id"]
        self.assertEqual(self._days(leave_id), Decimal("6.00"))

        resp = self.client.patch(f"{URL}{leave_id}/", {"employee": other.pk}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        # موظف يعمل الجُمَع: أيام العمل تختلف فيُعاد الاشتقاق.
        self.assertEqual(self._days(leave_id), Decimal("7.00"))

    def test_a_month_long_leave_no_longer_consumes_a_near_zero_balance(self):
        employee = self._employee(code="E-LV3", basic="9000", insured=False, insurance_wage="0")
        resp = self._post(
            start=datetime.date(2027, 3, 1), end=datetime.date(2027, 3, 31), days="0.5", employee=employee
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        # الطلب الصحيح يستهلك أيام العمل الفعلية (27 في مارس 2027) لا 0.5.
        resp = self._post(start=datetime.date(2027, 3, 1), end=datetime.date(2027, 3, 31), employee=employee)
        self.assertEqual(resp.status_code, 201, resp.content)
        leave = LeaveRequest.objects.get(pk=resp.data["id"])
        self.assertEqual(leave.days, Decimal("27.00"))
        leave.status = LeaveRequest.Status.APPROVED
        leave.save(update_fields=("status",))
        annual = leave_balance(employee, 2027)["balances"]["annual"]
        self.assertEqual(Decimal(annual["used"]), Decimal("27.00"))
