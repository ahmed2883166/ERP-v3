"""مراجعة 16 ديسمبر — القسم 6، البند 15/87: مركز التكلفة على مرتبات
الموظف (بند مرتبات) يصل إلى سطور المصروف في قيد الترحيل، ويُلتقط وقت
الاحتساب فلا يتغيّر بعد الترحيل، ويظهر في التقرير التحليلي — ومن بلا
مركز يقع في سلة «بدون مركز تكلفة».
"""

from decimal import Decimal

from accounting.services import effective_journal_lines
from cost_centers.models import CostCenter
from hr.models import PayrollCycle
from hr.tests import HrTestBase
from reports.services import analytical_expenses


class PayrollCostCenterTests(HrTestBase):
    def _posted_entry(self, cycle):
        posting = cycle.postings.filter(is_current=True).first()
        self.assertIsNotNone(posting)
        return posting.journal_entry

    def test_payroll_expense_lines_carry_the_employee_cost_center(self):
        center = CostCenter.objects.create(company=self.company, code="CC-SALES", name="مبيعات")
        emp = self._employee()
        emp.cost_center = center
        emp.save(update_fields=["cost_center"])
        self._fund("100000")
        cycle = self._run_cycle_to(self._cycle(), "posted")
        result = cycle.results.get(employee=emp)
        # لقطة وقت الاحتساب.
        self.assertEqual(result.cost_center_id, center.pk)
        entry = self._posted_entry(cycle)
        expense_lines = [
            line
            for line in effective_journal_lines(self.company).filter(entry=entry, debit__gt=0)
            if line.account.code in ("6200", "6210")
        ]
        self.assertTrue(expense_lines)
        for line in expense_lines:
            self.assertEqual(line.cost_center_id, center.pk, line.account.code)
        # الأسطر غير المصروفية (الالتزامات/الاستقطاعات) بلا مركز.
        non_expense = [
            line
            for line in effective_journal_lines(self.company).filter(entry=entry)
            if not line.account.code.startswith("6")
        ]
        self.assertTrue(non_expense)
        self.assertTrue(all(line.cost_center_id is None for line in non_expense))
        # التقرير التحليلي يعرض المصروف تحت المركز.
        report = analytical_expenses(self.company, cycle.period_start, cycle.period_end)
        row = next(row for row in report["centers"] if row["code"] == "CC-SALES")
        self.assertGreater(Decimal(row["total"]), Decimal("0"))

    def test_employee_without_cost_center_lands_in_the_no_center_bucket(self):
        emp = self._employee()
        self._fund("100000")
        cycle = self._run_cycle_to(self._cycle(), "posted")
        result = cycle.results.get(employee=emp)
        self.assertIsNone(result.cost_center_id)
        entry = self._posted_entry(cycle)
        self.assertTrue(
            all(line.cost_center_id is None for line in effective_journal_lines(self.company).filter(entry=entry))
        )
        report = analytical_expenses(self.company, cycle.period_start, cycle.period_end)
        buckets = {row["code"]: row for row in report["centers"]}
        self.assertIn(None, buckets)
        self.assertEqual(buckets[None]["name"], "بدون مركز تكلفة")
        self.assertGreater(Decimal(buckets[None]["total"]), Decimal("0"))

    def test_moving_the_employee_later_does_not_reclassify_posted_payroll(self):
        first = CostCenter.objects.create(company=self.company, code="CC-A", name="أ")
        second = CostCenter.objects.create(company=self.company, code="CC-B", name="ب")
        emp = self._employee()
        emp.cost_center = first
        emp.save(update_fields=["cost_center"])
        self._fund("100000")
        cycle = self._run_cycle_to(self._cycle(), "posted")
        entry = self._posted_entry(cycle)
        emp.cost_center = second
        emp.save(update_fields=["cost_center"])
        lines = effective_journal_lines(self.company).filter(entry=entry, account__code="6200")
        self.assertTrue(all(line.cost_center_id == first.pk for line in lines))
        # دورة جديدة تُحتسب بالمركز الجديد.
        next_cycle_id = self._cycle(period=("2027-02-01", "2027-02-28"), payment="2027-03-05")
        next_cycle = PayrollCycle.objects.get(pk=next_cycle_id)
        self.client.post(f"/api/hr/payroll-cycles/{next_cycle_id}/calculate/", {}, format="json")
        next_result = next_cycle.results.get(employee=emp)
        self.assertEqual(next_result.cost_center_id, second.pk)
