"""بند M-048 (مراجعة 18/12) — لا تسوية ضريبية سنوية تراكمية.

الحساب الشهري يطبّق شرائح الضريبة على الوعاء السنوي المكافئ (الشهري × 12)،
فموظف بدأ ١٦ يناير تُخصم منه ضريبة لا تعرف أنه لن يعمل ١٢ شهرًا، ومن ينتهي
في نصف السنة لا يُصحَّح له شيء. التسوية تُقارن الضريبة السنوية على الوعاء
التراكمي الفعلي (من الدورات المرحّلة أو المصروفة) بالمخصوم فعلًا.
"""

import datetime
from decimal import Decimal

from hr.models import PayrollCycle, PayrollResult
from hr.services import calculate_payroll_cycle
from hr.tests import HrTestBase

JAN_2027 = ("2027-01-01", "2027-01-31")
APR_2027 = ("2027-04-01", "2027-04-30")
JUL_2027 = ("2027-07-01", "2027-07-31")
DEC_2027 = ("2027-12-01", "2027-12-31")


class AnnualTaxSettlementTests(HrTestBase):
    def _settle(self, cycle_id, employee):
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
        return {line.code_snapshot: line.amount for line in result.lines.all()}

    def _post(self, cycle_id):
        self._run_cycle_to(cycle_id, "posted")

    def test_hire_in_december_gets_a_refund(self):
        # بدأ ١ ديسمبر: الضريبة الشهرية حُسبت على وعاء سنة كاملة (×12)،
        # والوعاء التراكمي الفعلي شهر واحد — الفرق رد للموظف.
        employee = self._employee(code="E941", basic="30000", insured=False, insurance_wage="0", hire="2027-12-01")
        dec = self._cycle(period=DEC_2027, payment="2028-01-05")
        calculate_payroll_cycle(dec, actor=self.user)
        result = PayrollResult.objects.get(cycle_id=dec, employee=employee)
        settlement = [line for line in result.lines.all() if line.code_snapshot == "TAX-SETTLE"]
        self.assertEqual(len(settlement), 1)
        self.assertEqual(settlement[0].kind_snapshot, "earning")
        self.assertLess(Decimal(settlement[0].calculation_snapshot["annual_adjustment"]), 0)

    def test_zero_tax_april_does_not_settle_before_december(self):
        employee = self._employee(code="E942", basic="9000", insured=False, insurance_wage="0")
        apr = self._cycle(period=APR_2027, payment="2027-05-05")
        calculate_payroll_cycle(apr, actor=self.user)
        self.assertNotIn("TAX-SETTLE", self._settle(apr, employee))

    def test_leaving_mid_year_triggers_the_settlement(self):
        employee = self._employee(code="E943", basic="30000", insured=False, insurance_wage="0")
        employee.termination_date = datetime.date(2027, 7, 31)
        employee.employment_status = employee.EmploymentStatus.RESIGNED
        employee.save(update_fields=["termination_date", "employment_status"])
        jan = self._cycle(period=JAN_2027, payment="2027-02-05")
        self._post(jan)
        jul = self._cycle(period=JUL_2027, payment="2027-08-05")
        calculate_payroll_cycle(jul, actor=self.user)
        self.assertIn("TAX-SETTLE", self._settle(jul, employee))

    def test_unposted_cycles_in_the_year_block_the_settlement(self):
        employee = self._employee(code="E944", basic="30000", insured=False, insurance_wage="0")
        # دورة محسوبة غير مرحّلة في نفس السنة.
        stray = self._cycle(period=APR_2027, payment="2027-05-05")
        calculate_payroll_cycle(stray, actor=self.user)
        self.assertEqual(PayrollCycle.objects.get(pk=stray).status, PayrollCycle.Status.CALCULATED)
        dec = self._cycle(period=DEC_2027, payment="2028-01-05")
        from django.core.exceptions import ValidationError

        with self.assertRaises(ValidationError):
            calculate_payroll_cycle(dec, actor=self.user)
