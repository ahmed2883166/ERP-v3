"""مراجعة ١٨ ديسمبر — عيوب احتساب الأيام وسنوات الخدمة ورصيد الإجازات.

١) تعيين/خروج في شهر ٣١ يومًا كان يدفع الشهر كاملًا (سقف ٣٠ يومًا).
٢) سنوات الخدمة كانت تُسقط يوم النهاية، فتتأخر مكافأة نهاية الخدمة يومًا.
٣) الموظف الجديد كان يأخذ استحقاق الإجازة السنوية كاملًا فور التعيين.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from hr.models import Employee, PayrollResultLine
from hr.services import calculate_payroll_cycle, end_of_service_amount, leave_balance
from hr.tests import HrTestBase
from hr.tests_leftovers import make_company, make_employee

JAN = (datetime.date(2027, 1, 1), datetime.date(2027, 1, 31))
FEB_2027 = (datetime.date(2027, 2, 1), datetime.date(2027, 2, 28))


class MonthProrationTests(HrTestBase):
    """البند ١: أيام الاستحقاق على أيام الشهر الفعلية."""

    def _basic(self, cycle_id, employee):
        return PayrollResultLine.objects.get(
            result__cycle_id=cycle_id, result__employee=employee, code_snapshot="BASIC"
        )

    def test_full_thirty_one_day_month_stays_full_salary(self):
        employee = self._employee(code="E950", basic="10000", insured=False, insurance_wage="0")
        cycle_id = self._cycle(period=JAN, payment="2027-02-05")
        calculate_payroll_cycle(cycle_id, actor=self.user)
        line = self._basic(cycle_id, employee)
        self.assertEqual(line.amount, Decimal("10000.00"))
        self.assertEqual(Decimal(line.calculation_snapshot["payable_days"]), Decimal("30"))

    def test_hire_on_second_of_31_day_month_loses_the_missing_day(self):
        # عمل ٣٠ يومًا من ٣١: 30 × 30/31 = 29.0323 يومًا.
        employee = self._employee(code="E951", basic="10000", insured=False, insurance_wage="0", hire="2027-01-02")
        cycle_id = self._cycle(period=JAN, payment="2027-02-05")
        calculate_payroll_cycle(cycle_id, actor=self.user)
        line = self._basic(cycle_id, employee)
        self.assertEqual(line.amount, Decimal("9677.43"))
        self.assertEqual(Decimal(line.calculation_snapshot["payable_days"]), Decimal("29.0323"))

    def test_exit_on_thirtieth_of_31_day_month_loses_the_missing_day(self):
        employee = self._employee(code="E952", basic="10000", insured=False, insurance_wage="0")
        employee.termination_date = datetime.date(2027, 1, 30)
        employee.status = Employee.Status.RESIGNED
        employee.save(update_fields=["termination_date", "status"])
        cycle_id = self._cycle(period=JAN, payment="2027-02-05")
        calculate_payroll_cycle(cycle_id, actor=self.user)
        line = self._basic(cycle_id, employee)
        self.assertEqual(line.amount, Decimal("9677.43"))

    def test_short_february_prorates_on_its_own_length(self):
        # فبراير ٢٨ يومًا: نصف الشهر (١٤ يومًا) = نصف الراتب، لا 15/30.
        employee = self._employee(code="E953", basic="10000", insured=False, insurance_wage="0", hire="2027-02-15")
        cycle_id = self._cycle(period=FEB_2027, payment="2027-03-05")
        calculate_payroll_cycle(cycle_id, actor=self.user)
        line = self._basic(cycle_id, employee)
        self.assertEqual(line.amount, Decimal("5000.00"))


class ServiceYearsBoundaryTests(TestCase):
    """البند ٢: تاريخ النهاية آخر يوم خدمة شاملًا."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company(country="SA")

    def _amount(self, hire, end, reason):
        employee = make_employee(self.company, self.branch, code=f"E{reason}", hire=hire, salary="10000")
        return end_of_service_amount(employee, end_date=end, reason=reason)

    def test_completing_two_years_counts_the_last_day(self):
        end = datetime.date(2027, 12, 31)
        self.assertEqual(self._amount("2026-01-01", end, "resignation")["amount"], "3333.33")
        self.assertEqual(self._amount("2026-01-01", end, "termination")["amount"], "10000.00")

    def test_day_before_completion_stays_below_two_years(self):
        # ٣٠ ديسمبر آخر يوم خدمة: سنتان لم تكتملا، فالاستقالة بلا مكافأة.
        end = datetime.date(2027, 12, 30)
        self.assertEqual(self._amount("2026-01-01", end, "resignation")["amount"], "0.00")


class NewHireLeaveEntitlementTests(HrTestBase):
    """البند ٣: استحقاق الإجازة يُبنى بالخدمة لا يُمنح كاملًا فور التعيين."""

    def test_december_hire_gets_only_its_share_of_the_year(self):
        employee = self._employee(code="E960", basic="10000", insured=False, insurance_wage="0", hire="2026-12-01")
        balances = leave_balance(employee, year=2026)["balances"]
        # ٣١ يوم خدمة من ٣٦٥ يومًا: 21 × 31/365 = 1.78.
        self.assertEqual(balances["annual"]["entitlement"], "1.78")
        self.assertEqual(balances["sick"]["entitlement"], "0.59")

    def test_next_full_year_gets_the_full_entitlement(self):
        employee = self._employee(code="E961", basic="10000", insured=False, insurance_wage="0", hire="2026-12-01")
        balances = leave_balance(employee, year=2027)["balances"]
        self.assertEqual(balances["annual"]["entitlement"], "21.00")

    def test_employee_hired_before_the_year_keeps_full_entitlement(self):
        employee = self._employee(code="E962", basic="10000", insured=False, insurance_wage="0", hire="2025-06-01")
        balances = leave_balance(employee, year=2027)["balances"]
        self.assertEqual(balances["annual"]["entitlement"], "21.00")
