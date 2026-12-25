"""بند ١٢(أ+ب) — وعاء أجر نهاية الخدمة: بدلات FORMULA بعلامة صريحة.

قرار ٢٠ ديسمبر ٢٠٢٦: بدل FORMULA لا يُقيَّم تلقائيًا خارج دورة مرتبات (يعتمد
على سياق الشهر)، ويُقرأ الوعاء من **آخر مرتب مرحّل** للموظف: الأساسي المحتسب
+ بنود الاستحقاق المعلَّمة «بدل مستمر — يدخل أجر نهاية الخدمة». الثابت
والنسبي داخلان افتراضيًا، وFORMULA واليدوي بقرار المستخدم.
"""

from decimal import Decimal

from hr.models import EmployeeComponent, PayrollComponent
from hr.services import (
    component_in_eos_base,
    last_posted_payroll_wage,
    last_wage_for_eos,
)
from hr.tests import HrTestBase

JAN_2027 = ("2027-01-01", "2027-01-31")


class EosBaseComponentFlagTests(HrTestBase):
    def _component(self, code, method, *, value="0", formula="", recurring=False):
        return PayrollComponent.objects.create(
            company=self.company,
            code=code,
            name_ar=code,
            kind=PayrollComponent.Kind.EARNING,
            method=method,
            formula=formula,
            default_value=Decimal(value),
            is_recurring=recurring,
        )

    def _assign(self, employee, component, value="0"):
        return EmployeeComponent.objects.create(
            employee=employee,
            component=component,
            value=Decimal(value),
            effective_from=employee.hire_date,
            is_active=True,
        )

    def test_fixed_and_percent_enter_the_base_by_default(self):
        fixed = self._component("A-FIX", PayrollComponent.Method.FIXED, value="2000")
        percent = self._component("A-PCT", PayrollComponent.Method.PERCENT_BASIC, value="10")
        self.assertTrue(component_in_eos_base(fixed))
        self.assertTrue(component_in_eos_base(percent))

    def test_formula_is_out_unless_flagged(self):
        plain = self._component("A-FORM", PayrollComponent.Method.FORMULA, formula="basic * 0.05")
        flagged = self._component("A-FORM-R", PayrollComponent.Method.FORMULA, formula="basic * 0.05", recurring=True)
        self.assertFalse(component_in_eos_base(plain))
        self.assertTrue(component_in_eos_base(flagged))

    def test_manual_is_out_unless_flagged(self):
        plain = self._component("A-MAN", PayrollComponent.Method.MANUAL, value="500")
        flagged = self._component("A-MAN-R", PayrollComponent.Method.MANUAL, value="500", recurring=True)
        self.assertFalse(component_in_eos_base(plain))
        self.assertTrue(component_in_eos_base(flagged))

    def test_deduction_component_never_enters_the_base(self):
        component = PayrollComponent.objects.create(
            company=self.company,
            code="D-X",
            name_ar="D-X",
            kind=PayrollComponent.Kind.DEDUCTION,
            method=PayrollComponent.Method.FIXED,
            default_value=Decimal("100"),
            is_recurring=True,
        )
        self.assertFalse(component_in_eos_base(component))


class EosBaseFromLastPostedPayrollTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self.employee = self._employee(code="E930", basic="30000", insured=False, insurance_wage="0")

    def _component(self, code, method, *, value="0", formula="", recurring=False):
        return PayrollComponent.objects.create(
            company=self.company,
            code=code,
            name_ar=code,
            kind=PayrollComponent.Kind.EARNING,
            method=method,
            formula=formula,
            default_value=Decimal(value),
            is_recurring=recurring,
        )

    def _assign(self, component, value="0"):
        return EmployeeComponent.objects.create(
            employee=self.employee,
            component=component,
            value=Decimal(value),
            effective_from=self.employee.hire_date,
            is_active=True,
        )

    def _posted_cycle(self):
        cycle_id = self._cycle(period=JAN_2027, payment="2027-02-05")
        self._run_cycle_to(cycle_id, "posted")
        return cycle_id

    def test_base_reads_the_posted_payroll_and_flagged_allowances(self):
        fixed = self._component("A-FIX", PayrollComponent.Method.FIXED, value="2000")
        formula = self._component("A-FORM", PayrollComponent.Method.FORMULA, formula="basic * 0.05")
        flagged = self._component("A-FORM-R", PayrollComponent.Method.FORMULA, formula="basic * 0.05", recurring=True)
        for component, value in ((fixed, "2000"), (formula, "0"), (flagged, "0")):
            self._assign(component, value)
        self._posted_cycle()

        # 30,000 أساسي + 2,000 ثابت + 1,500 (5% معلَّمة) — و1,500 غير المعلَّمة خارج الوعاء.
        self.assertEqual(last_posted_payroll_wage(self.employee, JAN_2027[1]), Decimal("33500.00"))
        self.assertEqual(last_wage_for_eos(self.employee, JAN_2027[1]), Decimal("33500.00"))

    def test_unflagged_formula_stays_out_of_the_base(self):
        formula = self._component("A-FORM", PayrollComponent.Method.FORMULA, formula="basic * 0.05")
        self._assign(formula)
        self._posted_cycle()
        self.assertEqual(last_posted_payroll_wage(self.employee, JAN_2027[1]), Decimal("30000.00"))

    def test_without_posted_payroll_the_contractual_wage_is_used(self):
        fixed = self._component("A-FIX", PayrollComponent.Method.FIXED, value="2000")
        formula = self._component("A-FORM-R", PayrollComponent.Method.FORMULA, formula="basic * 0.05", recurring=True)
        self._assign(fixed, "2000")
        self._assign(formula)
        # دورة محسوبة غير مرحّلة: ما بتُقرأش في الوعاء.
        cycle_id = self._cycle(period=JAN_2027, payment="2027-02-05")
        self._run_cycle_to(cycle_id, "calculated")
        self.assertIsNone(last_posted_payroll_wage(self.employee, JAN_2027[1]))
        # السقوط على الأجر التعاقدي: أساسي + البدلات المستمرة (الثابت والنسبي فقط).
        self.assertEqual(last_wage_for_eos(self.employee, JAN_2027[1]), Decimal("32000.00"))

    def test_earning_tax_settlement_refund_is_not_wage(self):
        self._posted_cycle()
        # دورة تانية فيها رد ضريبة (TAX-SETTLE earning) لا يدخل الوعاء.
        from hr.models import PayrollResult

        result = PayrollResult.objects.get(cycle__period_start=JAN_2027[0], employee=self.employee)
        self.assertNotIn("TAX-SETTLE", {line.code_snapshot for line in result.lines.all()})
        self.assertEqual(last_posted_payroll_wage(self.employee, JAN_2027[1]), Decimal("30000.00"))
