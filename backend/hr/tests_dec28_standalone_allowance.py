"""العلاوة غير المضمومة (٢٨ ديسمبر ٢٠٢٦): بند مستقل معزول.

قاعدة أحمد: «غير المضمومة ما تلمسش الأساس ولا التأمين ولا نهاية الخدمة».
البند المستقل نسبة من الأساسي يرتفع معه، ومبلغ ثابت كما هو، وفي الحالتين
خارج وعاء نهاية الخدمة وخارج أجر التأمين.
"""

import datetime
from decimal import Decimal

from hr.models import EmployeeComponent, PayrollComponent, SalaryIncreaseDecision
from hr.services import apply_salary_increase, approve_salary_increase, component_in_eos_base
from hr.tests import HrTestBase

JAN_2027_START = datetime.date(2027, 1, 1)


class StandaloneAllowanceTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self.employee = self._employee(code="E001", basic="10000", insurance_wage="10000")

    def _decision(self, increase_type, value, name="علاوة غلاء معيشة"):
        decision = SalaryIncreaseDecision.objects.create(
            company=self.company,
            title="قرار علاوة غير مضمومة",
            increase_type=increase_type,
            value=Decimal(value),
            scope=SalaryIncreaseDecision.Scope.LIST,
            apply_mode=SalaryIncreaseDecision.ApplyMode.STANDALONE,
            component_name=name,
            effective_year=2027,
            effective_month=1,
            status=SalaryIncreaseDecision.Status.APPROVED,
            created_by=self.user,
            approved_by=self.approver,
        )
        decision.employees.set([self.employee])
        return decision

    def _apply(self, decision):
        apply_salary_increase(decision.pk, actor=self.approver)

    def _component_of(self):
        assignment = EmployeeComponent.objects.filter(employee=self.employee, is_active=True).exclude(
            component__code__in=("TAX", "INS-EMP", "INS-EMPR")
        )
        return assignment.select_related("component").get().component

    def test_standalone_percent_keeps_the_percentage_on_the_component(self):
        decision = self._decision(SalaryIncreaseDecision.IncreaseType.PERCENT, "10")
        self._apply(decision)
        component = self._component_of()
        self.assertEqual(component.method, PayrollComponent.Method.PERCENT_BASIC)
        self.assertEqual(component.base, PayrollComponent.Base.BASIC)
        assignment = EmployeeComponent.objects.get(employee=self.employee, component=component)
        # النسبة نفسها (١٠٪) لا الفرق المحوَّل لمبلغ: البند يرتفع مع الأساسي.
        self.assertEqual(assignment.value, Decimal("10.0000"))

    def test_standalone_percent_does_not_touch_the_basic(self):
        decision = self._decision(SalaryIncreaseDecision.IncreaseType.PERCENT, "10")
        self._apply(decision)
        self.employee.refresh_from_db()
        self.assertEqual(self.employee.basic_salary, Decimal("10000.0000"))
        self.assertEqual(self.employee.insurance_wage, Decimal("10000.0000"))
        self.assertFalse(self.employee.salary_history.filter(effective_date__gte=JAN_2027_START).exists())

    def test_standalone_fixed_assigns_the_increase_amount(self):
        decision = self._decision(SalaryIncreaseDecision.IncreaseType.FIXED, "500")
        self._apply(decision)
        component = self._component_of()
        self.assertEqual(component.method, PayrollComponent.Method.FIXED)
        assignment = EmployeeComponent.objects.get(employee=self.employee, component=component)
        self.assertEqual(assignment.value, Decimal("500.0000"))

    def test_standalone_component_is_outside_the_eos_base(self):
        decision = self._decision(SalaryIncreaseDecision.IncreaseType.PERCENT, "10")
        self._apply(decision)
        component = self._component_of()
        self.assertTrue(component.excludes_from_eos_base)
        self.assertFalse(component_in_eos_base(component))

    def test_regular_allowance_stays_inside_the_eos_base(self):
        """البند القائم بلا العلامة يبقى داخل الوعاء — لا تغيير سلوك."""
        component = PayrollComponent.objects.create(
            company=self.company,
            code="ALLOW-HOUS",
            name_ar="بدل سكن",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.FIXED,
            default_value=Decimal("1500"),
        )
        self.assertFalse(component.excludes_from_eos_base)
        self.assertTrue(component_in_eos_base(component))

    def test_existing_allowance_in_the_eos_base_is_not_reused(self):
        """بند قائم بنفس الاسم وداخل الوعاء لا يُعاد استخدامه للعلاوة غير المضمومة."""
        regular = PayrollComponent.objects.create(
            company=self.company,
            code="ALLOW-HOUS",
            name_ar="علاوة غلاء معيشة",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.PERCENT_BASIC,
            default_value=Decimal("5"),
        )
        decision = self._decision(SalaryIncreaseDecision.IncreaseType.PERCENT, "10")
        self._apply(decision)
        component = self._component_of()
        self.assertNotEqual(component.pk, regular.pk)
        self.assertTrue(component.excludes_from_eos_base)
        self.assertTrue(component_in_eos_base(regular))

    def test_standalone_component_has_an_expense_account_for_posting(self):
        decision = self._decision(SalaryIncreaseDecision.IncreaseType.PERCENT, "10")
        self._apply(decision)
        self.assertIsNotNone(self._component_of().expense_account_id)

    def test_merge_mode_still_updates_the_basic(self):
        """الضم على الأساسي كما هو: الأساس يتغيّر وأجر التأمين يُراجع في شهر المراجعة."""
        decision = SalaryIncreaseDecision.objects.create(
            company=self.company,
            title="قرار ضم",
            increase_type=SalaryIncreaseDecision.IncreaseType.FIXED,
            value=Decimal("1000"),
            scope=SalaryIncreaseDecision.Scope.LIST,
            apply_mode=SalaryIncreaseDecision.ApplyMode.MERGE_BASIC,
            effective_year=2027,
            effective_month=1,
            status=SalaryIncreaseDecision.Status.APPROVED,
            created_by=self.user,
            approved_by=self.approver,
        )
        decision.employees.set([self.employee])
        self._apply(decision)
        self.employee.refresh_from_db()
        self.assertEqual(self.employee.basic_salary, Decimal("11000.0000"))
