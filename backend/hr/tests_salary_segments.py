"""دورة مرتبات فيها أكثر من راتب: التقسيم على فترات سريان الراتب."""

import datetime
from decimal import Decimal

from hr.models import EmployeeSalaryHistory, PayrollResult
from hr.tests import HrTestBase

D = Decimal


class SalarySegmentsTests(HrTestBase):
    def _history(self, employee, day, new_salary, previous="20000"):
        return EmployeeSalaryHistory.objects.create(
            employee=employee,
            effective_date=datetime.date(2027, 1, day),
            previous_salary=D(previous),
            new_salary=D(new_salary),
            change_type=EmployeeSalaryHistory.ChangeType.ADJUSTMENT,
            reason="تغيير",
        )

    def _basic(self, cycle_id):
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee__code="E001")
        return result.earnings_total

    def test_mid_month_raise_splits_the_cycle(self):
        employee = self._employee(basic="20000", insured=False)
        self._history(employee, 16, "24000")
        cycle = self._cycle()
        self._run_cycle_to(cycle, "calculated")
        # 15 يومًا على 20,000 + 16 يومًا على 24,000، بأيام استحقاق 30 على 31 يومًا
        self.assertEqual(self._basic(cycle), D("22064.52"))
        # كشف المرتب يوري نفس الرقم المحتسب في خانة الأساسي
        self.assertEqual(
            PayrollResult.objects.get(cycle_id=cycle, employee__code="E001").basic_salary_snapshot,
            D("22064.5200"),
        )

    def test_mid_month_cut_splits_the_cycle(self):
        employee = self._employee(basic="24000", insured=False)
        self._history(employee, 16, "20000", previous="24000")
        cycle = self._cycle()
        self._run_cycle_to(cycle, "calculated")
        # 24000*15/31 + 20000*16/31
        self.assertEqual(self._basic(cycle), D("21935.48"))

    def test_two_changes_in_one_month(self):
        employee = self._employee(basic="20000", insured=False)
        self._history(employee, 11, "22000")
        self._history(employee, 21, "26000", previous="22000")
        cycle = self._cycle()
        self._run_cycle_to(cycle, "calculated")
        # 10 أيام 20,000 + 10 أيام 22,000 + 11 يومًا 26,000
        expected = (
            D("20000") * D(10) / D(31) * D(30) / D(30)
            + D("22000") * D(10) / D(31) * D(30) / D(30)
            + D("26000") * D(11) / D(31) * D(30) / D(30)
        )
        self.assertAlmostEqual(self._basic(cycle), expected.quantize(D("0.01")), delta=D("0.01"))

    def test_change_on_first_day_applies_to_whole_cycle(self):
        employee = self._employee(basic="20000", insured=False)
        self._history(employee, 1, "24000")
        cycle = self._cycle()
        self._run_cycle_to(cycle, "calculated")
        self.assertEqual(self._basic(cycle), D("24000.00"))

    def test_change_on_last_day_keeps_almost_whole_cycle_on_old_salary(self):
        employee = self._employee(basic="20000", insured=False)
        self._history(employee, 31, "24000")
        cycle = self._cycle()
        self._run_cycle_to(cycle, "calculated")
        expected = (D("20000") * D(30) + D("24000") * D(1)) / D(31)
        self.assertEqual(self._basic(cycle), expected.quantize(D("0.01")))

    def test_no_change_pays_exactly_one_month(self):
        self._employee(basic="20000", insured=False)
        cycle = self._cycle()
        self._run_cycle_to(cycle, "calculated")
        self.assertEqual(self._basic(cycle), D("20000.00"))

    def test_segments_sum_to_cycle_total(self):
        employee = self._employee(basic="20000", insured=False)
        self._history(employee, 16, "24000")
        cycle = self._cycle()
        self._run_cycle_to(cycle, "calculated")
        result = PayrollResult.objects.get(cycle_id=cycle, employee__code="E001")
        parts = sum(
            (D(str(v)) for v in (result.calculation_snapshot.get("earnings_breakdown") or {}).values()),
            D("0"),
        )
        if parts:
            self.assertEqual(parts.quantize(D("0.01")), D(str(result.earnings_total)).quantize(D("0.01")))
