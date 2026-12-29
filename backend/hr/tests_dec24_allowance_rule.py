"""قاعدة العلاوة: تضم على الأساسي أو بند مستقل، والمستحقون بالدرجة والمسمى.

- البند المستقل لا يلمس الأساسي ولا أجر التأمين.
- الافتراضي (تضم على الأساسي) كما هو: سجل راتب مؤرخ وأجر تأمين لا يتغير
  خارج شهر المراجعة.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from hr.models import (
    Department,
    EmployeeComponent,
    EmployeeSalaryHistory,
    JobGrade,
    JobPosition,
    PayrollComponent,
    SalaryIncreaseDecision,
)
from hr.services import apply_salary_increase
from hr.tests import HrTestBase

EFFECTIVE = datetime.date(2026, 12, 1)


class AllowanceRuleTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self.dept = Department.objects.create(company=self.company, code="AL-D1", name_ar="الإنتاج")
        self.grade = JobGrade.objects.create(company=self.company, code="AL-G1", name_ar="الدرجة الثانية")
        self.pos = JobPosition.objects.create(
            company=self.company, code="AL-P1", name_ar="فني", department=self.dept, grade=self.grade
        )
        self.graded = self._employee(code="AL1", basic="10000", insured=True, insurance_wage="7000")
        self.graded.position = self.pos
        self.graded.department = self.dept
        self.graded.save()
        self.other = self._employee(code="AL2", basic="9000", insured=True, insurance_wage="6000")

    def _decision(self, **kwargs):
        body = dict(
            company=self.company,
            title="علاوة ديسمبر",
            increase_type=SalaryIncreaseDecision.IncreaseType.FIXED,
            value=Decimal("500"),
            scope=SalaryIncreaseDecision.Scope.ALL,
            effective_year=EFFECTIVE.year,
            effective_month=EFFECTIVE.month,
            status=SalaryIncreaseDecision.Status.APPROVED,
        )
        body.update(kwargs)
        return SalaryIncreaseDecision.objects.create(**body)

    def test_merge_basic_raises_basic_and_leaves_insurance_wage(self):
        decision = self._decision()
        apply_salary_increase(decision.pk, actor=self.user)
        self.graded.refresh_from_db()
        self.assertEqual(self.graded.basic_salary, Decimal("10500.00"))
        self.assertEqual(self.graded.insurance_wage, Decimal("7000.00"))
        self.assertTrue(EmployeeSalaryHistory.objects.filter(employee=self.graded, effective_date=EFFECTIVE).exists())

    def test_standalone_creates_named_component_without_touching_basic(self):
        decision = self._decision(
            apply_mode=SalaryIncreaseDecision.ApplyMode.STANDALONE,
            component_name="علاوة غلاء معيشة",
        )
        apply_salary_increase(decision.pk, actor=self.user)
        self.graded.refresh_from_db()
        self.assertEqual(self.graded.basic_salary, Decimal("10000.00"))
        self.assertEqual(self.graded.insurance_wage, Decimal("7000.00"))
        self.assertFalse(EmployeeSalaryHistory.objects.filter(employee=self.graded, effective_date=EFFECTIVE).exists())
        # اسم سطر الاستحقاق = عنوان القرار (قرار أحمد ٢٨/١٢).
        component = PayrollComponent.objects.get(company=self.company, name_ar="علاوة ديسمبر")
        self.assertEqual(component.kind, PayrollComponent.Kind.EARNING)
        assignment = EmployeeComponent.objects.get(employee=self.graded, component=component)
        self.assertEqual(assignment.value, Decimal("500.00"))
        self.assertEqual(assignment.effective_from, EFFECTIVE)

    def test_standalone_requires_component_name(self):
        decision = self._decision(apply_mode=SalaryIncreaseDecision.ApplyMode.STANDALONE, component_name="")
        with self.assertRaises(ValidationError):
            apply_salary_increase(decision.pk, actor=self.user)
        self.graded.refresh_from_db()
        self.assertEqual(self.graded.basic_salary, Decimal("10000.00"))

    def test_grade_filter_targets_only_graded_employees(self):
        decision = self._decision(grade=self.grade)
        apply_salary_increase(decision.pk, actor=self.user)
        self.graded.refresh_from_db()
        self.other.refresh_from_db()
        self.assertEqual(self.graded.basic_salary, Decimal("10500.00"))
        self.assertEqual(self.other.basic_salary, Decimal("9000.00"))
