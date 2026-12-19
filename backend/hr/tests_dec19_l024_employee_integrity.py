"""بند L-024 (مراجعة 18/12) — سلامة مرجعية ناقصة في التعيين.

ثلاثة أبواب كانت مفتوحة:
١) مدير = نفسه، أو سلسلة مديرين دائرية (أ ← ب ← أ) — فتنكسر تقارير
   التسلسل الإداري ومسار اعتماد الإجازة بلا نهاية.
٢) إدارة تتبع فرعًا آخر غير فرع الموظف — فيظهر في تقارير إدارة لا تخصه.
٣) عقدان متداخلان براتبين مختلفين — فلا يُعرف راتب الموظف في تلك الفترة.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError

from core.models import Branch
from hr.models import Department, EmployeeContract
from hr.tests import HrTestBase


class EmployeeReferentialIntegrityTests(HrTestBase):
    def _employee(self, code):
        return super()._employee(code=code, hire="2026-01-01")

    def test_employee_cannot_be_their_own_manager(self):
        employee = self._employee("E981")
        employee.manager = employee
        with self.assertRaises(ValidationError):
            employee.full_clean()

    def test_manager_cycle_is_refused(self):
        first = self._employee("E982")
        second = self._employee("E983")
        second.manager = first
        second.save()
        first.manager = second
        with self.assertRaises(ValidationError):
            first.full_clean()

    def test_department_from_another_branch_is_refused(self):
        other_branch = Branch.objects.create(company=self.company, name="فرع ثالث")
        department = Department.objects.create(
            company=self.company, code="D-OTHER", name_ar="إدارة الفرع الآخر", branch=other_branch
        )
        employee = self._employee("E984")
        employee.department = department
        with self.assertRaises(ValidationError):
            employee.full_clean()

    def test_company_wide_department_without_branch_is_accepted(self):
        department = Department.objects.create(company=self.company, code="D-ALL", name_ar="إدارة عامة")
        employee = self._employee("E985")
        employee.department = department
        employee.full_clean()

    def _contract(self, employee, start, end, salary):
        return EmployeeContract(
            employee=employee,
            start_date=start,
            end_date=end,
            salary=Decimal(salary),
        )

    def test_overlapping_contracts_with_different_salaries_are_refused(self):
        employee = self._employee("E986")
        self._contract(employee, datetime.date(2026, 1, 1), datetime.date(2026, 12, 31), "9000").save()
        overlapping = self._contract(employee, datetime.date(2026, 6, 1), datetime.date(2027, 5, 31), "12000")
        with self.assertRaises(ValidationError):
            overlapping.full_clean()

    def test_overlapping_contracts_with_the_same_salary_are_allowed(self):
        employee = self._employee("E987")
        self._contract(employee, datetime.date(2026, 1, 1), datetime.date(2026, 12, 31), "9000").save()
        same_salary = self._contract(employee, datetime.date(2026, 6, 1), datetime.date(2027, 5, 31), "9000")
        same_salary.full_clean()

    def test_back_to_back_contracts_are_allowed(self):
        employee = self._employee("E988")
        self._contract(employee, datetime.date(2026, 1, 1), datetime.date(2026, 12, 31), "9000").save()
        following = self._contract(employee, datetime.date(2027, 1, 1), None, "12000")
        following.full_clean()
