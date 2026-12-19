"""سقف التأمين يُقص لكل شريحة قبل الترجيح، لا على المتوسط (تقرير HR خمس سنوات).

العطل: `insurance_base_for_period` كان يُنادى بلا `min_base`/`max_base`،
فيرجّح الأجرين ثم يُقص الناتج مرة واحدة في `_clamp_insurance_base` عند حساب
القسط. نصف شهر بأجر ١٠٬٠٠٠ ونصف بأجر ٣٠٬٠٠٠ مع سقف ١٦٬٧٠٠ كان يعطي متوسطًا
٢٠٬٠٠٠ ← ١٦٬٧٠٠، والصحيح قص كل شريحة أولًا: (١٠٬٠٠٠ + ١٦٬٧٠٠) ÷ ٢ = ١٣٬٣٥٠.
"""

import datetime
from decimal import Decimal

from hr.models import EmployeeInsuranceEvent
from hr.services import _insurance_rates, insurance_base_for_period
from hr.tests import HrTestBase

APRIL_2027 = (datetime.date(2027, 4, 1), datetime.date(2027, 4, 30))


class InsuranceCapPerSegmentTests(HrTestBase):
    def _insured(self, code="E-CAP", wage="10000"):
        return self._employee(code=code, basic=wage, insured=True, insurance_wage=wage, hire="2026-01-01")

    def _raise_to(self, employee, wage, day=16):
        EmployeeInsuranceEvent.objects.create(
            employee=employee,
            action=EmployeeInsuranceEvent.Action.WAGE_CHANGE,
            event_date=datetime.date(2027, 4, day),
            insurance_wage_snapshot=Decimal(wage),
        )

    def test_the_cap_applies_to_each_segment_before_weighting(self):
        employee = self._insured()
        self._raise_to(employee, "30000")
        base = insurance_base_for_period(
            employee, *APRIL_2027, min_base=Decimal("2700"), max_base=Decimal("16700")
        )
        # 15 يومًا × 10,000 (تحت السقف) + 15 يومًا × 16,700 (مقصوص) ÷ 30
        self.assertEqual(base, Decimal("13350.0000"))

    def test_without_a_cap_the_weighted_average_is_unchanged(self):
        employee = self._insured()
        self._raise_to(employee, "30000")
        base = insurance_base_for_period(employee, *APRIL_2027)
        # بلا سقف: (10,000 + 30,000) ÷ 2 — سلوك ما قبل الإصلاح محفوظ لغير المقصوص.
        self.assertEqual(base, Decimal("20000.0000"))

    def test_a_single_segment_is_capped_as_before(self):
        employee = self._insured(wage="30000")
        base = insurance_base_for_period(
            employee, *APRIL_2027, min_base=Decimal("2700"), max_base=Decimal("16700")
        )
        self.assertEqual(base, Decimal("16700.0000"))

    def test_the_payroll_cycle_uses_the_capped_prorated_base(self):
        """التكامل: دورة مرتبات حقيقية تقرأ الأساس المقصوص لا المتوسط المقصوص."""
        from hr.models import PayrollResult
        from hr.services import calculate_payroll_cycle

        employee = self._insured()
        self._raise_to(employee, "30000")
        cycle_id = self._cycle(period=("2027-04-01", "2027-04-30"), payment="2027-05-05")
        calculate_payroll_cycle(cycle_id, actor=self.user)
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
        line = result.lines.get(code_snapshot="INS-EMP")
        self.assertEqual(Decimal(str(line.calculation_snapshot["insurance_base"])), Decimal("13350"))
