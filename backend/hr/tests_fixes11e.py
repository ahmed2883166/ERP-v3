"""اختبارات fixes11e: توزيع بدل/رصيد الإجازة وسجل تغييرات الراتب."""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError

from hr.models import AttendanceRecord, LeaveRequest, PayrollCycle
from hr.services import (
    accumulated_annual_leave,
    change_employee_salary,
    leave_balance,
    salary_for_date,
)
from hr.tests import FUTURE_START, FUTURE_START_2, FUTURE_START_3, HrTestBase


class LeaveDistributionTests(HrTestBase):
    def _leave(self, employee, start, end, days):
        return LeaveRequest.objects.create(
            employee=employee,
            kind="annual",
            start_date=start,
            end_date=end,
            days=Decimal(days),
            status=LeaveRequest.Status.APPROVED,
        )

    def test_leave_split_across_years_and_report_date(self):
        employee = self._employee(code="L001", hire="2024-01-01")
        # 30 ديسمبر 2025 إلى 5 يناير 2026 = 7 أيام تقويمية، منها
        # الجمعة 2 يناير راحة؛ أيام العمل 2 في 2025 و4 في 2026.
        self._leave(employee, datetime.date(2025, 12, 30), datetime.date(2026, 1, 5), "7")

        balance_2025 = leave_balance(employee, year=2025)
        balance_2026_at_jan_2 = leave_balance(employee, year=2026, as_of_date=datetime.date(2026, 1, 2))
        balance_2026_at_jan_5 = leave_balance(employee, year=2026, as_of_date=datetime.date(2026, 1, 5))

        self.assertEqual(balance_2025["balances"]["annual"]["used"], "2.00")
        self.assertEqual(balance_2026_at_jan_2["balances"]["annual"]["used"], "1.00")
        self.assertEqual(balance_2026_at_jan_5["balances"]["annual"]["used"], "4.00")

    def test_accumulated_leave_stops_at_eos_date(self):
        employee = self._employee(code="L002", hire="2025-01-01")
        self._leave(employee, datetime.date(2025, 12, 30), datetime.date(2026, 1, 5), "7")

        # حتى 2 يناير (آخر يوم خدمة شاملًا): سنة + يومان = استحقاق 21.12،
        # والمخصوم أيام عمل 30 و31 ديسمبر و1 يناير فقط (3)، لا الطلب كله
        # ولا ما بعد EOS.
        self.assertEqual(
            accumulated_annual_leave(employee, end_date=datetime.date(2026, 1, 2)),
            Decimal("18.12"),
        )

    def test_friday_and_recorded_holiday_are_not_leave_working_days(self):
        employee = self._employee(code="L003", hire="2025-01-01")
        self._leave(employee, datetime.date(2026, 1, 1), datetime.date(2026, 1, 4), "4")
        AttendanceRecord.objects.create(
            employee=employee,
            work_date=datetime.date(2026, 1, 3),
            status=AttendanceRecord.Status.HOLIDAY,
        )

        balance = leave_balance(employee, year=2026, as_of_date=datetime.date(2026, 1, 4))
        # الخميس والأحد فقط؛ الجمعة راحة والسبت عطلة مسجلة.
        self.assertEqual(balance["balances"]["annual"]["used"], "2.00")

    def test_partial_recorded_days_distributed_by_working_days(self):
        employee = self._employee(code="L004", hire="2025-01-01")
        # الاثنين إلى الجمعة: 4 أيام عمل، سُجل منها يومان فقط.
        self._leave(employee, datetime.date(2026, 1, 5), datetime.date(2026, 1, 9), "2")

        balance = leave_balance(employee, year=2026, as_of_date=datetime.date(2026, 1, 7))
        self.assertEqual(balance["balances"]["annual"]["used"], "1.50")


class SalaryHistoryTests(HrTestBase):
    def test_previous_salary_ordering_and_conflicting_backdate_refused(self):
        employee = self._employee(code="S001", basic="10000", hire="2026-01-01")

        feb = change_employee_salary(employee, "12000", FUTURE_START_2, "raise")
        mar = change_employee_salary(employee, "13000", FUTURE_START_3, "raise")

        self.assertEqual(feb.previous_salary, Decimal("10000.00"))
        self.assertEqual(mar.previous_salary, Decimal("12000.00"))
        self.assertEqual(salary_for_date(employee, FUTURE_START - datetime.timedelta(days=1)), Decimal("10000.00"))
        self.assertEqual(salary_for_date(employee, FUTURE_START_2), Decimal("12000.00"))
        self.assertEqual(salary_for_date(employee, FUTURE_START_3 - datetime.timedelta(days=1)), Decimal("12000.00"))
        self.assertEqual(salary_for_date(employee, FUTURE_START_3), Decimal("13000.00"))

        with self.assertRaises(ValidationError):
            change_employee_salary(employee, "12500", FUTURE_START_2 + datetime.timedelta(days=14), "correction")
        with self.assertRaises(ValidationError):
            change_employee_salary(employee, "14000", FUTURE_START_3, "correction")
        self.assertEqual(employee.salary_history.count(), 2)
        employee.refresh_from_db()
        # راتبا التغييرين بسريان 2028 (مستقبلي): البطاقة تبقى على الساري اليوم،
        # والسجل يحمل الجديد لكل تاريخ سريانه (مراجعة 14/12).
        self.assertEqual(employee.basic_salary, Decimal("10000.00"))
        self.assertEqual(salary_for_date(employee, FUTURE_START_3), Decimal("13000.00"))

    def test_salary_change_affects_future_payroll_not_past_period(self):
        employee = self._employee(
            code="S002",
            basic="10000",
            insured=False,
            insurance_wage="0",
            hire="2026-01-01",
        )
        change_employee_salary(employee, "12000", datetime.date(2027, 2, 1), "raise")

        january_id = self._cycle()
        january = self._run_cycle_to(january_id, "calculated")
        february_id = self._cycle(
            period=(datetime.date(2027, 2, 1), datetime.date(2027, 2, 28)),
            payment="2027-03-05",
        )
        february = self._run_cycle_to(february_id, "calculated")

        january_result = january.results.get(employee=employee)
        february_result = february.results.get(employee=employee)
        self.assertEqual(january_result.basic_salary_snapshot, Decimal("10000.00"))
        self.assertEqual(february_result.basic_salary_snapshot, Decimal("12000.00"))
        self.assertTrue(PayrollCycle.objects.filter(pk=january_id).exists())
