"""أساس احتساب البند ومعادلته: نسبة من الأجر التأميني، أو من الأساسي
مع البدلات، أو معادلة بمتغيّرات محددة — كلها على الخادم.

- «الأجر التأميني» يُقصّ على الحد الأدنى والأقصى قبل النسبة.
- «الأساسي + البدلات» يرى ما حُسب قبله فقط (ترتيب الإسناد).
- المعادلة لا تنفّذ كودًا: أي اسم أو نداء خارج المتغيّرات المعلنة يُرفض.
- بند مستخدم في دورات مكافآت لا يُفعَّل عليه «يؤثر في أجر التأمين».
"""

from decimal import Decimal

from django.core.exceptions import ValidationError

from hr.models import BonusLine, BonusRun, EmployeeComponent, PayrollComponent, PayrollResult
from hr.services import calculate_payroll_cycle
from hr.tests import HrTestBase


class ComponentBaseTests(HrTestBase):
    def _component(self, code, *, method, base="basic", formula="", value="10", kind=None):
        return PayrollComponent.objects.create(
            company=self.company,
            code=code,
            name_ar=f"بند {code}",
            kind=kind or PayrollComponent.Kind.EARNING,
            method=method,
            base=base,
            formula=formula,
            default_value=Decimal(value),
            is_active=True,
        )

    def _assign(self, employee, component, value=None):
        return EmployeeComponent.objects.create(
            employee=employee,
            component=component,
            value=value,
            effective_from=employee.hire_date,
        )

    def _amounts(self, cycle_id, employee):
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
        return {line.code_snapshot: line.amount for line in result.lines.all()}

    def test_percent_of_insurance_wage_is_clamped_to_the_period_limits(self):
        employee = self._employee(code="E951", basic="30000", insured=True, insurance_wage="20000")
        component = self._component("PCT-INS", method=PayrollComponent.Method.PERCENT_BASIC, base="insurance_wage")
        self._assign(employee, component)
        cycle_id = self._cycle()
        calculate_payroll_cycle(cycle_id, actor=self.user)
        # الحد الأقصى لأجر التأمين 16,700 × 10% = 1,670 (لا 20,000 × 10%).
        self.assertEqual(self._amounts(cycle_id, employee)["PCT-INS"], Decimal("1670.00"))

    def test_percent_of_basic_stays_the_default(self):
        employee = self._employee(code="E952", basic="30000", insured=True, insurance_wage="30000")
        component = self._component("PCT-BASIC", method=PayrollComponent.Method.PERCENT_BASIC)
        self._assign(employee, component)
        cycle_id = self._cycle()
        calculate_payroll_cycle(cycle_id, actor=self.user)
        self.assertEqual(self._amounts(cycle_id, employee)["PCT-BASIC"], Decimal("3000.00"))

    def test_percent_of_basic_plus_allowances_sees_earlier_components(self):
        employee = self._employee(code="E953", basic="30000", insured=False, insurance_wage="0")
        allowance = self._component(
            "A-ALLOW", method=PayrollComponent.Method.FIXED, value="2000", kind=PayrollComponent.Kind.EARNING
        )
        percent = self._component("B-PCT", method=PayrollComponent.Method.PERCENT_BASIC, base="basic_plus_allowances")
        self._assign(employee, allowance)
        self._assign(employee, percent)
        cycle_id = self._cycle()
        calculate_payroll_cycle(cycle_id, actor=self.user)
        amounts = self._amounts(cycle_id, employee)
        self.assertEqual(amounts["A-ALLOW"], Decimal("2000.00"))
        self.assertEqual(amounts["B-PCT"], Decimal("3200.00"), amounts)

    def test_formula_uses_declared_variables_only(self):
        employee = self._employee(code="E954", basic="30000", insured=False, insurance_wage="0")
        component = self._component(
            "FORM-1",
            method=PayrollComponent.Method.FORMULA,
            formula="basic * 0.1 + days * 100",
            value="0",
        )
        self._assign(employee, component)
        cycle_id = self._cycle()
        calculate_payroll_cycle(cycle_id, actor=self.user)
        # 30,000 × 10% + 30 يومًا × 100 = 6,000
        self.assertEqual(self._amounts(cycle_id, employee)["FORM-1"], Decimal("6000.00"))

    def test_formula_with_unknown_name_is_refused_on_save(self):
        component = self._component("FORM-BAD", method=PayrollComponent.Method.FORMULA, formula="salary * 2", value="0")
        with self.assertRaises(ValidationError) as ctx:
            component.full_clean()
        self.assertIn("salary", str(ctx.exception))

    def test_formula_cannot_call_functions(self):
        component = self._component(
            "FORM-EVIL",
            method=PayrollComponent.Method.FORMULA,
            formula="__import__('os').system('id')",
            value="0",
        )
        with self.assertRaises(ValidationError):
            component.full_clean()

    def test_formula_requires_an_expression(self):
        component = self._component("FORM-EMPTY", method=PayrollComponent.Method.FORMULA, formula="", value="0")
        with self.assertRaises(ValidationError) as ctx:
            component.full_clean()
        self.assertIn("معادلة", str(ctx.exception))

    def test_insurance_flag_is_refused_on_a_bonus_component(self):
        employee = self._employee(code="E955", basic="30000", insured=True, insurance_wage="30000")
        component = self._component("BONUS-LOCK", method=PayrollComponent.Method.FIXED, value="500")
        run = BonusRun.objects.create(
            company=self.company,
            title="دورة مكافآت",
            component=component,
            scope=BonusRun.Scope.LIST,
            calculation=BonusRun.Calculation.FIXED,
            value=Decimal("500"),
        )
        BonusLine.objects.create(run=run, employee=employee, amount=Decimal("500"))
        component.affects_insurance_base = True
        with self.assertRaises(ValidationError) as ctx:
            component.full_clean()
        self.assertIn("المكافأة", str(ctx.exception))


class StatutoryComponentUniquenessTests(HrTestBase):
    """بند واحد لكل طريقة قانونية في الشركة — التكرار يخصم مرتين."""

    def test_second_tax_component_is_refused(self):
        duplicate = PayrollComponent(
            company=self.company,
            code="TAX-2",
            name_ar="ضريبة أخرى",
            kind=PayrollComponent.Kind.DEDUCTION,
            method=PayrollComponent.Method.PROGRESSIVE_TAX,
            is_active=True,
        )
        with self.assertRaises(ValidationError) as ctx:
            duplicate.full_clean()
        self.assertIn("يوجد بند", str(ctx.exception))

    def test_second_insurance_component_is_refused(self):
        duplicate = PayrollComponent(
            company=self.company,
            code="INS-EMP-2",
            name_ar="تأمينات موظف أخرى",
            kind=PayrollComponent.Kind.DEDUCTION,
            method=PayrollComponent.Method.EMPLOYEE_INSURANCE,
            is_active=True,
        )
        with self.assertRaises(ValidationError) as ctx:
            duplicate.full_clean()
        self.assertIn("تأمينات موظف", str(ctx.exception))

    def test_inactive_duplicate_is_allowed_and_edited_component_passes(self):
        existing = PayrollComponent.objects.get(company=self.company, code="TAX")
        existing.name_ar = "ضريبة كسب العمل"
        existing.full_clean()
        stopped = PayrollComponent.objects.create(
            company=self.company,
            code="TAX-OLD",
            name_ar="ضريبة قديمة",
            kind=PayrollComponent.Kind.DEDUCTION,
            method=PayrollComponent.Method.PROGRESSIVE_TAX,
            is_active=False,
        )
        stopped.full_clean()

    def test_a_component_assigned_once_is_counted_once_in_the_cycle(self):
        employee = self._employee(code="E981", basic="30000", insured=True, insurance_wage="30000")
        component = PayrollComponent.objects.create(
            company=self.company,
            code="ONCE-PCT",
            name_ar="بدل ثابت",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.PERCENT_BASIC,
            default_value=Decimal("10"),
            is_active=True,
        )
        EmployeeComponent.objects.create(employee=employee, component=component, effective_from=employee.hire_date)
        cycle_id = self._cycle()
        calculate_payroll_cycle(cycle_id, actor=self.user)
        lines = [
            line
            for line in PayrollResult.objects.get(cycle_id=cycle_id, employee=employee).lines.all()
            if line.code_snapshot == "ONCE-PCT"
        ]
        self.assertEqual(len(lines), 1, [line.code_snapshot for line in lines])
        self.assertEqual(lines[0].amount, Decimal("3000.00"))
