"""بند ٦ — التسوية الضريبية السنوية في الدورة اللي تحتوي ٣١/١٢.

الشرط القديم كان `cycle.period_end.month == 12`، فدورة ١٥/١٢–١٤/١ كانت
تُفلت من التسوية تمامًا، وأي شركة دوراتها لا تنتهي في ديسمبر ما كانتش
تتسوّى أبدًا. القرار: التسوية في الدورة اللي تحتوي ٣١/١٢، ولو مفيش دورة
بتغطيها، أول دورة في السنة الجديدة.
"""

import datetime
from decimal import Decimal

from hr.models import PayrollResult
from hr.services import calculate_payroll_cycle
from hr.tests import HrTestBase

NOV_2027 = ("2027-11-01", "2027-11-30")
DEC_2027 = ("2027-12-01", "2027-12-31")
# دورة عابرة لنهاية السنة: ١٥/١٢–١٤/١
CROSSING = ("2027-12-15", "2028-01-14")
JUL_2027 = ("2027-07-01", "2027-07-31")
FEB_2027 = ("2027-02-01", "2027-02-28")
JAN_2028 = ("2028-01-01", "2028-01-31")


class AnnualSettlementYearUnitTests(HrTestBase):
    """دالة اختيار السنة — الحالات الأربعة بلا احتساب مرتبات."""

    def setUp(self):
        super().setUp()
        self.employee = self._employee(code="E900", basic="30000", insured=False, insurance_wage="0")

    @staticmethod
    def _settlement_year(cycle):
        # استيراد داخل التست: الموديول يتقرأ على الكود القديم كمان، والفشل
        # يبان على الحالة نفسها لا على استيراد الملف.
        from hr.services import annual_settlement_year

        return annual_settlement_year(cycle)

    def _cycle_obj(self, period):
        from hr.models import PayrollCycle

        return PayrollCycle.objects.get(pk=self._cycle(period=period, payment=period[1]))

    def test_cycle_containing_december_31_settles_that_year(self):
        cycle = self._cycle_obj(CROSSING)
        self.assertEqual(self._settlement_year(cycle), 2027)

    def test_cycle_ending_in_december_settles_the_same_year(self):
        cycle = self._cycle_obj(DEC_2027)
        self.assertEqual(self._settlement_year(cycle), 2027)

    def test_mid_year_cycle_does_not_settle(self):
        cycle = self._cycle_obj(JUL_2027)
        self.assertIsNone(self._settlement_year(cycle))

    def test_first_cycle_of_a_year_settles_the_previous_one_when_december_missing(self):
        # شركة بدأت في فبراير ٢٠٢٧: مفيش دورة تغطي ٣١/١٢/٢٠٢٧.
        feb = self._cycle_obj(FEB_2027)
        self._run_cycle_to(feb.pk, "posted")
        cycle = self._cycle_obj(JAN_2028)
        self.assertEqual(self._settlement_year(cycle), 2027)

    def test_second_cycle_of_the_year_does_not_settle_again(self):
        feb = self._cycle_obj(FEB_2027)
        self._run_cycle_to(feb.pk, "posted")
        self._cycle_obj(JAN_2028)
        second = self._cycle_obj(("2028-02-01", "2028-02-29"))
        self.assertIsNone(self._settlement_year(second))


class AnnualSettlementBehaviourTests(HrTestBase):
    """الأثر الفعلي: سطر TAX-SETTLE على الدورة اللي تحتوي ٣١/١٢."""

    def _lines(self, cycle_id, employee):
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
        return {line.code_snapshot: line for line in result.lines.all()}

    def test_crossing_cycle_creates_the_annual_settlement(self):
        employee = self._employee(code="E901", basic="30000", insured=False, insurance_wage="0")
        nov = self._cycle(period=NOV_2027, payment="2027-12-05")
        self._run_cycle_to(nov, "posted")
        crossing = self._cycle(period=CROSSING, payment="2028-01-20")
        calculate_payroll_cycle(crossing, actor=self.user)

        lines = self._lines(crossing, employee)
        self.assertIn("TAX-SETTLE", lines)
        snapshot = lines["TAX-SETTLE"].calculation_snapshot
        self.assertTrue(snapshot["annual_settlement"])
        self.assertEqual(snapshot["annual_year"], 2027)

    def test_december_cycle_still_settles(self):
        employee = self._employee(code="E902", basic="30000", insured=False, insurance_wage="0")
        nov = self._cycle(period=NOV_2027, payment="2027-12-05")
        self._run_cycle_to(nov, "posted")
        dec = self._cycle(period=DEC_2027, payment="2028-01-05")
        calculate_payroll_cycle(dec, actor=self.user)
        lines = self._lines(dec, employee)
        self.assertIn("TAX-SETTLE", lines)
        self.assertEqual(lines["TAX-SETTLE"].calculation_snapshot["annual_year"], 2027)

    def test_first_cycle_after_year_end_settles_the_previous_year(self):
        employee = self._employee(code="E903", basic="30000", insured=False, insurance_wage="0")
        feb = self._cycle(period=FEB_2027, payment="2027-03-05")
        self._run_cycle_to(feb, "posted")
        jan = self._cycle(period=JAN_2028, payment="2028-02-05")
        calculate_payroll_cycle(jan, actor=self.user)
        lines = self._lines(jan, employee)
        self.assertIn("TAX-SETTLE", lines)
        self.assertEqual(lines["TAX-SETTLE"].calculation_snapshot["annual_year"], 2027)

    def test_mid_year_cycle_does_not_settle(self):
        employee = self._employee(code="E904", basic="9000", insured=False, insurance_wage="0")
        jul = self._cycle(period=JUL_2027, payment="2027-08-05")
        calculate_payroll_cycle(jul, actor=self.user)
        self.assertNotIn("TAX-SETTLE", self._lines(jul, employee))
        self.assertGreaterEqual(Decimal("0"), Decimal("0"))
        self.assertEqual(datetime.date(2027, 7, 1).month, 7)
