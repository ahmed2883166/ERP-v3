"""تفعيل التأمين بعد إنشاء الموظف يُسند بنود التأمينات النظامية.

- منع الازدواج بالتحقق من **طريقة** البند وإسناد سارٍ في تاريخ الحدث،
  لا بمعرّف المكوّن: شركة عندها بندان بنفس الطريقة لا تُسند لهما معًا.
- غياب البند النظامي للشركة رفض صريح برسالة واضحة، لا تجاوز صامت.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase

from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from hr.models import Employee, EmployeeComponent, PayrollComponent, PayrollResult
from hr.services import calculate_payroll_cycle, preview_payroll_cycle, record_insurance_event, sync_insurance_state
from hr.tests import HrTestBase
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles

EVENT_DAY = datetime.date(2026, 4, 1)


class InsuranceActivationAssignsStatutoryComponentsTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="ins-admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        self.employee = Employee.objects.create(
            company=self.company,
            branch=self.branch,
            code="EMP-INS-1",
            full_name_ar="موظف تأمين",
            hire_date=datetime.date(2025, 1, 1),
            currency=self.company.currency,
            basic_salary=Decimal("10000"),
            is_insured=False,
        )
        self.emp_component = PayrollComponent.objects.create(
            company=self.company,
            code="INS-EMP",
            name_ar="تأمينات موظف",
            kind=PayrollComponent.Kind.DEDUCTION,
            method=PayrollComponent.Method.EMPLOYEE_INSURANCE,
        )
        self.employer_component = PayrollComponent.objects.create(
            company=self.company,
            code="INS-EMPR",
            name_ar="تأمينات صاحب عمل",
            kind=PayrollComponent.Kind.EMPLOYER_SHARE,
            method=PayrollComponent.Method.EMPLOYER_INSURANCE,
        )

    def _enroll(self):
        record_insurance_event(
            self.employee, action="enroll", event_date=EVENT_DAY, insurance_wage=Decimal("9000"), actor=self.user
        )
        self.employee.refresh_from_db()
        sync_insurance_state(self.employee, as_of=EVENT_DAY, actor=self.user)
        self.employee.refresh_from_db()

    def test_enrollment_assigns_both_statutory_components(self):
        self._enroll()
        self.assertTrue(self.employee.is_insured)
        assigned = set(
            EmployeeComponent.objects.filter(employee=self.employee, is_active=True).values_list(
                "component__code", flat=True
            )
        )
        self.assertEqual(assigned, {"INS-EMP", "INS-EMPR"})
        row = EmployeeComponent.objects.get(employee=self.employee, component=self.emp_component)
        self.assertEqual(row.effective_from, EVENT_DAY)
        self.assertIsNone(row.value)

    def test_two_components_of_the_same_method_are_not_both_assigned(self):
        # بند ثانٍ بنفس طريقة التأمين (بند جديد بدل القديم).
        PayrollComponent.objects.create(
            company=self.company,
            code="INS-EMP-NEW",
            name_ar="تأمينات موظف (جديد)",
            kind=PayrollComponent.Kind.DEDUCTION,
            method=PayrollComponent.Method.EMPLOYEE_INSURANCE,
        )
        self._enroll()
        rows = EmployeeComponent.objects.filter(
            employee=self.employee, component__method=PayrollComponent.Method.EMPLOYEE_INSURANCE
        )
        self.assertEqual(rows.count(), 1)

    def test_missing_statutory_component_raises_a_clear_error(self):
        self.employer_component.delete()
        with self.assertRaisesMessage(ValidationError, "بند نظامي"):
            self._enroll()

    def test_missing_employer_component_leaves_no_lone_employee_assignment(self):
        # الربط كله أو لا شيء: غياب INS-EMPR لا يترك INS-EMP وحيدًا (نصف تأمين).
        self.employer_component.delete()
        with self.assertRaises(ValidationError):
            self._enroll()
        self.assertFalse(EmployeeComponent.objects.filter(employee=self.employee).exists())

    def test_repeated_sync_does_not_duplicate_assignments(self):
        self._enroll()
        sync_insurance_state(self.employee, as_of=EVENT_DAY, actor=self.user)
        self.assertEqual(
            EmployeeComponent.objects.filter(employee=self.employee, component=self.emp_component).count(), 1
        )

    def test_existing_assignment_is_left_untouched(self):
        existing = EmployeeComponent.objects.create(
            employee=self.employee,
            component=self.emp_component,
            value=Decimal("500"),
            effective_from=datetime.date(2024, 1, 1),
            is_active=True,
        )
        self._enroll()
        existing.refresh_from_db()
        self.assertEqual(existing.effective_from, datetime.date(2024, 1, 1))
        self.assertEqual(existing.value, Decimal("500"))


class PayrollBlocksInsuredWithoutStatutoryComponentTests(HrTestBase):
    """موظف مؤمَّن عليه بلا بند نظامي كامل: توقف صريح قبل أي احتساب/ترحيل."""

    def _strip_employer_assignment(self, employee):
        EmployeeComponent.objects.filter(
            employee=employee, component__method=PayrollComponent.Method.EMPLOYER_INSURANCE
        ).update(is_active=False)

    def test_calculation_names_the_employee_and_the_missing_component(self):
        employee = self._employee(code="E810", insured=True, insurance_wage="30000")
        self._strip_employer_assignment(employee)
        cycle_id = self._cycle()
        with self.assertRaises(ValidationError) as ctx:
            calculate_payroll_cycle(cycle_id, actor=self.user)
        message = str(ctx.exception)
        self.assertIn(employee.full_name_ar, message)
        self.assertIn("INS-EMPR", message)
        self.assertFalse(PayrollResult.objects.filter(cycle_id=cycle_id).exists())

    def test_preview_raises_the_same_message_and_saves_nothing(self):
        employee = self._employee(code="E811", insured=True, insurance_wage="30000")
        self._strip_employer_assignment(employee)
        cycle_id = self._cycle()
        with self.assertRaises(ValidationError) as ctx:
            preview_payroll_cycle(cycle_id, actor=self.user)
        self.assertIn(employee.full_name_ar, str(ctx.exception))
        self.assertIn("INS-EMPR", str(ctx.exception))
        self.assertFalse(PayrollResult.objects.filter(cycle_id=cycle_id).exists())

    def test_one_broken_employee_stops_the_whole_cycle_without_partial_results(self):
        self._employee(code="E812", insured=True, insurance_wage="30000")
        broken = self._employee(code="E813", insured=True, insurance_wage="30000")
        self._strip_employer_assignment(broken)
        cycle_id = self._cycle()
        with self.assertRaises(ValidationError):
            calculate_payroll_cycle(cycle_id, actor=self.user)
        self.assertFalse(PayrollResult.objects.filter(cycle_id=cycle_id).exists())


class InsuranceAssignmentGapsCommandTests(HrTestBase):
    """أمر الإدارة يعرض المؤمَّن عليهم الناقص إسنادهم قبل النشر."""

    def _run(self):
        import io

        out = io.StringIO()
        call_command("insurance_assignment_gaps", company=self.company.pk, stdout=out)
        return out.getvalue()

    def test_command_lists_employee_and_missing_component(self):
        employee = self._employee(code="E820", insured=True, insurance_wage="30000")
        EmployeeComponent.objects.filter(
            employee=employee, component__method=PayrollComponent.Method.EMPLOYER_INSURANCE
        ).update(is_active=False)
        text = self._run()
        self.assertIn(employee.full_name_ar, text)
        self.assertIn("INS-EMPR", text)

    def test_command_reports_no_gaps_when_assignments_are_complete(self):
        self._employee(code="E821", insured=True, insurance_wage="30000")
        self.assertIn("لا يوجد", self._run())

    def test_period_mode_measures_intersection_not_today(self):
        import datetime as _dt

        from hr.services import insurance_assignment_gaps

        today = _dt.date.today()
        employee = self._employee(code="E830", insured=True, insurance_wage="30000")
        EmployeeComponent.objects.filter(employee=employee).update(effective_to=today - _dt.timedelta(days=1))
        # اليوم: إسناده منتهٍ ⇒ ناقص.
        self.assertIn(employee.pk, {emp.pk for emp, _ in insurance_assignment_gaps(self.company, as_of=today)})
        # الشهر الماضي: الإسناد كان ساريًا داخل الفترة ⇒ ليس ناقصًا فيها.
        last_day = today.replace(day=1) - _dt.timedelta(days=1)
        period_gaps = insurance_assignment_gaps(self.company, period_start=last_day.replace(day=1), period_end=last_day)
        self.assertNotIn(employee.pk, {emp.pk for emp, _ in period_gaps})

    def test_command_period_arguments_change_the_scope_line(self):
        import datetime as _dt
        import io

        today = _dt.date.today()
        last_day = today.replace(day=1) - _dt.timedelta(days=1)
        employee = self._employee(code="E831", insured=True, insurance_wage="30000")
        EmployeeComponent.objects.filter(employee=employee).update(effective_to=today - _dt.timedelta(days=1))
        out = io.StringIO()
        call_command(
            "insurance_assignment_gaps",
            company=self.company.pk,
            period_start=str(last_day.replace(day=1)),
            period_end=str(last_day),
            stdout=out,
        )
        self.assertIn("لا يوجد", out.getvalue())
