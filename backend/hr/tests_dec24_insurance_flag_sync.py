"""علامة «خاضع للتأمينات» في شاشة الموظف: إسناد تلقائي للحصتين وإيقاف بلا أثر رجعي.

قرار أحمد (٢٤ ديسمبر ٢٠٢٦): أول ما تُعلَّم العلامة يُسند بندا التأمين
(حصة العامل وحصة الشركة) تلقائيًا من قواعد التأمينات، وإلغاء العلامة
يوقف الحساب من الشهر التالي لا بأثر رجعي.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from hr.models import Employee, EmployeeComponent, PayrollComponent
from hr.services import seed_default_components, sync_insurance_assignments_on_flag_change
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles

AS_OF = datetime.date(2026, 3, 15)
MONTH_END = datetime.date(2026, 3, 31)


class InsuranceFlagSyncTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="flag-admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        seed_default_components(self.company)
        self.employee = Employee.objects.create(
            company=self.company,
            branch=self.branch,
            code="EMP-FLAG-1",
            full_name_ar="موظف علامة التأمين",
            hire_date=datetime.date(2025, 1, 1),
            currency=self.company.currency,
            basic_salary=Decimal("10000"),
            insurance_wage=Decimal("9000"),
            is_insured=False,
        )

    def _assignments(self):
        return EmployeeComponent.objects.filter(
            employee=self.employee,
            component__method__in=(
                PayrollComponent.Method.EMPLOYEE_INSURANCE,
                PayrollComponent.Method.EMPLOYER_INSURANCE,
            ),
        )

    def test_flag_on_assigns_both_shares(self):
        self.employee.is_insured = True
        self.employee.save(update_fields=("is_insured",))
        created = sync_insurance_assignments_on_flag_change(
            self.employee, was_insured=False, actor=self.user, as_of=AS_OF
        )
        self.assertEqual(len(created), 2)
        methods = set(self._assignments().values_list("component__method", flat=True))
        self.assertEqual(
            methods,
            {
                PayrollComponent.Method.EMPLOYEE_INSURANCE,
                PayrollComponent.Method.EMPLOYER_INSURANCE,
            },
        )

    def test_flag_on_is_idempotent(self):
        self.employee.is_insured = True
        self.employee.save(update_fields=("is_insured",))
        sync_insurance_assignments_on_flag_change(self.employee, was_insured=False, as_of=AS_OF)
        sync_insurance_assignments_on_flag_change(self.employee, was_insured=False, as_of=AS_OF)
        self.assertEqual(self._assignments().count(), 2)

    def test_flag_off_closes_at_month_end_without_retro(self):
        self.employee.is_insured = True
        self.employee.save(update_fields=("is_insured",))
        sync_insurance_assignments_on_flag_change(self.employee, was_insured=False, as_of=AS_OF)
        self.employee.is_insured = False
        self.employee.save(update_fields=("is_insured",))
        closed = sync_insurance_assignments_on_flag_change(self.employee, was_insured=True, as_of=AS_OF)
        self.assertEqual(len(closed), 2)
        for row in self._assignments():
            self.assertEqual(row.effective_to, MONTH_END)
            self.assertTrue(row.is_active)
        self.assertFalse(self._assignments().filter(effective_to__isnull=True).exists())

    def test_flag_off_leaves_other_components_alone(self):
        allowance = PayrollComponent.objects.create(
            company=self.company,
            code="ALLOW-HOUSE",
            name_ar="بدل سكن",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.FIXED,
            default_value=Decimal("500"),
        )
        EmployeeComponent.objects.create(
            employee=self.employee, component=allowance, effective_from=AS_OF, is_active=True
        )
        self.employee.is_insured = False
        self.employee.save(update_fields=("is_insured",))
        sync_insurance_assignments_on_flag_change(self.employee, was_insured=True, as_of=AS_OF)
        row = EmployeeComponent.objects.get(employee=self.employee, component=allowance)
        self.assertIsNone(row.effective_to)

    def test_unchanged_flag_is_noop(self):
        self.assertEqual(
            sync_insurance_assignments_on_flag_change(self.employee, was_insured=False, as_of=AS_OF),
            [],
        )
        self.assertEqual(self._assignments().count(), 0)
