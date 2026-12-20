"""بند ٢٢١ — دورة المرتبات تُحتسب بلقطة إعداداتها لا بإعدادات المجموعة الحية.

تعديل سقف التأمينات في مجموعة القواعد بعد احتساب دورة كان يغيّر مبلغها عند
إعادة الاحتساب (سطر INS-EMP يتحرك لسقف جديد)، فتختلف الدورة عن مبلغها
المرحّل. اللقطة المؤرخة على الدورة تمنع ذلك.
"""

from decimal import Decimal

from hr.models import PayrollCycle, PayrollResult
from hr.services import calculate_payroll_cycle
from hr.tests import HrTestBase

JAN_2027 = ("2027-01-01", "2027-01-31")


class PayrollCycleRuleSnapshotTests(HrTestBase):
    def _cycle_with_employee(self):
        employee = self._employee(code="E221", basic="51837", insured=True, insurance_wage="30000")
        cycle_id = self._cycle(period=JAN_2027, payment="2027-02-05")
        calculate_payroll_cycle(cycle_id, actor=self.user)
        return employee, cycle_id

    def _insurance_amount(self, cycle_id, employee):
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
        return result.lines.get(code_snapshot="INS-EMP").amount

    def test_the_calculation_stores_a_snapshot_on_the_cycle(self):
        _, cycle_id = self._cycle_with_employee()
        cycle = PayrollCycle.objects.get(pk=cycle_id)
        self.assertTrue(cycle.rule_configuration_snapshot, "اللقطة لازم تتكتب عند أول احتساب")
        self.assertEqual(cycle.rule_configuration_snapshot["_snapshot"]["rule_set"], cycle.rule_set_id)

    def test_changing_the_rule_set_does_not_rewrite_an_existing_cycle(self):
        employee, cycle_id = self._cycle_with_employee()
        before = self._insurance_amount(cycle_id, employee)
        self.assertEqual(before, Decimal("1837.00"))  # 16,700 × 11%

        # تعديل السقف في المجموعة الحية بعد الاحتساب. تعديل مباشر في
        # القاعدة (بلا `save` النموذج) لأن الحارس على النموذج يمنع تعديل
        # مجموعة مرتبطة بدورة — لكن التعديل ممكن من الشل/الإدارة/استيراد،
        # وهو ما يحمي منه اللقطة.
        configuration = dict(self.ruleset.configuration)
        insurance = dict(configuration.get("insurance") or {})
        insurance["max_base"] = "10000"
        configuration["insurance"] = insurance
        type(self.ruleset).objects.filter(pk=self.ruleset.pk).update(configuration=configuration)
        self.ruleset.refresh_from_db()

        calculate_payroll_cycle(cycle_id, actor=self.user)
        self.assertEqual(self._insurance_amount(cycle_id, employee), before)
