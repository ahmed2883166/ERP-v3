"""بند M-060 (مراجعة 18/12) — سجلات حضور وإجازة قبل التعيين أو بعد نهاية الخدمة.

كان الحضور والإجازة يُقبلان بأي تاريخ: أيام قبل التعيين تُخصم من رصيد
الإجازة وتدخل حساب الغياب، وأيام بعد نهاية الخدمة تدخل تقارير فترة لا خدمة
فيها. الآن السجل خارج نافذة الخدمة مرفوض برسالة تذكر التاريخ، والسجل داخلها
يمرّ كما كان.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError

from hr.models import AttendanceRecord, LeaveRequest
from hr.tests import HrTestBase

HIRE = datetime.date(2026, 3, 1)
EXIT = datetime.date(2026, 9, 30)


class ServiceWindowTests(HrTestBase):
    def _employee(self, code="E961", hire=HIRE):
        employee = super()._employee(code=code, hire=str(hire))
        return employee

    def _attendance(self, employee, work_date):
        return AttendanceRecord(
            employee=employee,
            work_date=work_date,
            status=AttendanceRecord.Status.PRESENT,
            worked_hours=Decimal("8"),
        )

    def _leave(self, employee, start, end, days="1"):
        return LeaveRequest(
            employee=employee,
            kind=LeaveRequest.Kind.ANNUAL,
            start_date=start,
            end_date=end,
            days=Decimal(days),
            status=LeaveRequest.Status.PENDING,
        )

    def test_attendance_before_hire_is_refused(self):
        employee = self._employee()
        with self.assertRaises(ValidationError):
            self._attendance(employee, HIRE - datetime.timedelta(days=1)).full_clean()

    def test_attendance_after_termination_is_refused(self):
        employee = self._employee()
        employee.termination_date = EXIT
        employee.employment_status = employee.EmploymentStatus.RESIGNED
        employee.save(update_fields=["termination_date", "employment_status"])
        with self.assertRaises(ValidationError):
            self._attendance(employee, EXIT + datetime.timedelta(days=1)).full_clean()

    def test_attendance_inside_service_is_accepted(self):
        employee = self._employee()
        record = self._attendance(employee, HIRE + datetime.timedelta(days=10))
        record.full_clean()

    def test_attendance_on_the_last_service_day_is_accepted(self):
        employee = self._employee()
        employee.termination_date = EXIT
        employee.employment_status = employee.EmploymentStatus.RESIGNED
        employee.save(update_fields=["termination_date", "employment_status"])
        self._attendance(employee, EXIT).full_clean()

    def test_leave_before_hire_is_refused(self):
        employee = self._employee()
        with self.assertRaises(ValidationError):
            self._leave(employee, HIRE - datetime.timedelta(days=3), HIRE - datetime.timedelta(days=1)).full_clean()

    def test_leave_ending_after_termination_is_refused(self):
        employee = self._employee()
        employee.termination_date = EXIT
        employee.employment_status = employee.EmploymentStatus.RESIGNED
        employee.save(update_fields=["termination_date", "employment_status"])
        with self.assertRaises(ValidationError):
            self._leave(employee, EXIT - datetime.timedelta(days=1), EXIT + datetime.timedelta(days=2)).full_clean()

    def test_leave_inside_service_is_accepted(self):
        employee = self._employee()
        self._leave(employee, HIRE + datetime.timedelta(days=20), HIRE + datetime.timedelta(days=21)).full_clean()
