"""HR-6أ: التسوية الضريبية السنوية لا تسقط لو غاب سطر الضريبة من ديسمبر.

قبل الإصلاح: التسوية تُنفَّذ فقط إذا وُجد سطر TAX في دورة ديسمبر
(`tax_line is not None`)، فإلغاء بند الضريبة قبل ديسمبر — أو عدم إسناده
له — يجعل الموظف يخرج من السنة بلا تسوية، وضريبة withheld على أساس سنة
كاملة لا تُصحَّح.

بعد الإصلاح: من دفع ضريبة في دورة مرحّلة هذه السنة يُسوَّى على أوعية
السنة كلها وضريبة الشهر صفر، ويظهر سطر TAX-SETTLE.
"""

from datetime import date

from hr.models import EmployeeComponent, PayrollResult

from .tests import HrTestBase


class YearEndSettlementWithoutDecemberTaxLineTests(HrTestBase):
    def test_settlement_runs_when_december_has_no_tax_line(self):
        employee = self._employee()
        june = self._cycle(period=(date(2027, 6, 1), date(2027, 6, 30)), payment="2027-07-05")
        self._run_cycle_to(june, "posted")

        # بند الضريبة يخرج من الإسناد قبل ديسمبر: لا سطر TAX في الدورة.
        EmployeeComponent.objects.filter(employee=employee, component__code="TAX").update(is_active=False)

        december = self._cycle(period=(date(2027, 12, 1), date(2027, 12, 31)), payment="2028-01-05")
        self._run_cycle_to(december, "calculated")

        result = PayrollResult.objects.get(cycle_id=december, employee=employee)
        codes = set(result.lines.values_list("code_snapshot", flat=True))
        self.assertNotIn("TAX", codes)
        self.assertIn("TAX-SETTLE", codes)
        line = result.lines.get(code_snapshot="TAX-SETTLE")
        self.assertTrue(line.calculation_snapshot.get("settled_without_december_tax_line"))
