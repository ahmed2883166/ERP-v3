"""موظف مؤمَّن عليه بلا أي إسناد نظامي: الاحتساب يُسند الناقص بدل إيقاف الدورة.

الحالة الواقعية (٢٧ ديسمبر ٢٠٢٦): شركة أُنشئت قبل زرع البنود النظامية، أو
موظف عُلِّمت عليه «خاضع للتأمينات» قبل وجود سينك التعليم، فبقيت العلامة
قائمة بلا إسناد. كانت الدورة تتوقف برسالة تطلب إسنادًا لا يملك المستخدم
طريقة لتنفيذه من الشاشة: البند النظامي لا يُسند يدويًا، وتاب «بنود
المرتبات» لا يعرض إلا ما أُسند.

الحارس باقٍ كما هو: إسناد **موجود** موقوف أو منتهٍ قرار مستخدم، والدورة
تتوقف عليه برسالة تقول السبب. وشركة بلا بند نظامي لا تُتجاوَز بصمت.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError

from hr.models import EmployeeComponent, PayrollComponent, PayrollResult
from hr.services import calculate_payroll_cycle
from hr.tests import HrTestBase

INSURANCE_METHODS = (
    PayrollComponent.Method.EMPLOYEE_INSURANCE,
    PayrollComponent.Method.EMPLOYER_INSURANCE,
)


class StatutoryAssignmentBackfillTests(HrTestBase):
    def _strip_insurance_rows(self, employee):
        """يمسح صفوف التأمين فقط ويترك الضريبة كما أسندها assign_default_components."""
        EmployeeComponent.objects.filter(employee=employee, component__method__in=INSURANCE_METHODS).delete()

    def _insurance_rows(self, employee):
        return EmployeeComponent.objects.filter(employee=employee, component__method__in=INSURANCE_METHODS)

    def test_calculation_backfills_employee_with_no_statutory_rows(self):
        employee = self._employee(code="E900", insured=True, insurance_wage="30000")
        self._strip_insurance_rows(employee)
        self.assertFalse(self._insurance_rows(employee).exists())

        cycle_id = self._cycle()
        calculate_payroll_cycle(cycle_id, actor=self.user)

        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
        codes = set(result.lines.values_list("code_snapshot", flat=True))
        self.assertIn("INS-EMP", codes)
        self.assertIn("INS-EMPR", codes)
        rows = self._insurance_rows(employee).filter(is_active=True)
        self.assertEqual(rows.count(), 2)
        self.assertEqual(
            set(rows.values_list("component__method", flat=True)),
            set(INSURANCE_METHODS),
        )

    def test_backfill_starts_at_the_cycle_period_not_today(self):
        employee = self._employee(code="E901", insured=True, insurance_wage="30000")
        self._strip_insurance_rows(employee)
        cycle_id = self._cycle()
        calculate_payroll_cycle(cycle_id, actor=self.user)

        starts = set(self._insurance_rows(employee).values_list("effective_from", flat=True))
        # سريان يغطي الدورة المحسوبة، لا تاريخ اليوم: صف بتاريخ اليوم كان
        # سيترك دورة شهر سابق بلا تأمينات رغم «إصلاح» الإسناد.
        self.assertEqual(len(starts), 1)
        self.assertLessEqual(next(iter(starts)), self._cycle_period_end(cycle_id))

    def _cycle_period_end(self, cycle_id):
        from hr.models import PayrollCycle

        return PayrollCycle.objects.get(pk=cycle_id).period_end

    def test_backfill_is_idempotent_across_recalculation(self):
        employee = self._employee(code="E902", insured=True, insurance_wage="30000")
        self._strip_insurance_rows(employee)
        cycle_id = self._cycle()
        calculate_payroll_cycle(cycle_id, actor=self.user)
        calculate_payroll_cycle(cycle_id, actor=self.user)
        self.assertEqual(self._insurance_rows(employee).count(), 2)

    def test_stopped_assignment_is_not_resurrected_and_blocks_with_the_reason(self):
        employee = self._employee(code="E903", insured=True, insurance_wage="30000")
        EmployeeComponent.objects.filter(
            employee=employee, component__method=PayrollComponent.Method.EMPLOYER_INSURANCE
        ).update(is_active=False)

        cycle_id = self._cycle()
        with self.assertRaises(ValidationError) as ctx:
            calculate_payroll_cycle(cycle_id, actor=self.user)
        message = str(ctx.exception)
        self.assertIn(employee.full_name_ar, message)
        self.assertIn("INS-EMPR", message)
        self.assertIn("موقوف", message)
        # ولا صف جديد اتعمل مكان الموقوف، ولا نتائج جزئية اتحفظت.
        self.assertEqual(
            self._insurance_rows(employee).filter(component__method=PayrollComponent.Method.EMPLOYER_INSURANCE).count(),
            1,
        )
        self.assertFalse(PayrollResult.objects.filter(cycle_id=cycle_id).exists())

    def test_company_without_statutory_components_still_stops_loudly(self):
        employee = self._employee(code="E904", insured=True, insurance_wage="30000")
        self._strip_insurance_rows(employee)
        PayrollComponent.objects.filter(company=self.company, method__in=INSURANCE_METHODS).update(is_active=False)

        with self.assertRaises(ValidationError) as ctx:
            calculate_payroll_cycle(self._cycle(), actor=self.user)
        message = str(ctx.exception)
        self.assertIn("تأمينات", message)
        self.assertIn("تعريف البنود", message)

    def test_uninsured_employee_is_untouched(self):
        employee = self._employee(code="E905", insured=False, insurance_wage="0")
        self._strip_insurance_rows(employee)
        cycle_id = self._cycle()
        calculate_payroll_cycle(cycle_id, actor=self.user)
        self.assertFalse(self._insurance_rows(employee).exists())
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
        self.assertFalse(result.lines.filter(code_snapshot__in=("INS-EMP", "INS-EMPR")).exists())

    def test_backfilled_row_carries_no_manual_value(self):
        employee = self._employee(code="E906", insured=True, insurance_wage="30000")
        self._strip_insurance_rows(employee)
        calculate_payroll_cycle(self._cycle(), actor=self.user)
        for row in self._insurance_rows(employee):
            self.assertIsNone(row.value)
            self.assertEqual(row.effective_from.year, 2027)
            self.assertGreaterEqual(row.effective_from.month, 1)
            self.assertEqual(Decimal(str(row.value or 0)), Decimal("0"))
