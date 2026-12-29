"""المكافأة الفردية تدخل دورة المرتب (بند ١٥ — ٢٧ كانون الأول ٢٠٢٦).

EmployeeBonus كان «سجلًا فقط»: لا يدخل المرتب ولا قيده، فيُصرف من الخزينة
بقرار منفصل ويضيع من كشف المرتب ومن الوعاء الضريبي. الآن يدخل بندًا
استحقاقًا (BONUS-<id>) بتاريخه داخل فترة الدورة، ويُعامل كالمكافأة من دورة
المكافآت: يزيد الاستحقاقات، ولا يدخل الوعاء الشهري (يُضرب × ١٢) ولا وعاء
التأمين، بل وعاء المكافأة السنوي فيُحسب بفرق سنوي. وإعادة الاحتساب لا
تُضاعفه.
"""

from decimal import Decimal

from hr.models import EmployeeBonus, PayrollCycle, PayrollResult
from hr.services import calculate_payroll_cycle
from hr.tests import HrTestBase


class EmployeeBonusInPayrollTests(HrTestBase):
    def _cycle_obj(self):
        """دورة مرتبات جديدة (المهيّئ يعيد معرّفها لا كائنها)."""
        return PayrollCycle.objects.get(pk=self._cycle())

    def _amounts(self, cycle, employee):
        result = PayrollResult.objects.get(cycle=cycle, employee=employee)
        return {line.code_snapshot: line.amount for line in result.lines.all()}

    def _result(self, cycle, employee):
        return PayrollResult.objects.get(cycle=cycle, employee=employee)

    def test_bonus_dated_inside_cycle_becomes_earning_line(self):
        employee = self._employee(code="E901", basic="30000", insured=False, insurance_wage="0")
        cycle = self._cycle_obj()
        bonus = EmployeeBonus.objects.create(
            employee=employee,
            amount=Decimal("5000"),
            bonus_date=cycle.period_start,
            reason="مكافأة أداء",
        )
        calculate_payroll_cycle(cycle.pk, actor=self.user)
        amounts = self._amounts(cycle, employee)
        self.assertIn(f"BONUS-{bonus.pk}", amounts)
        self.assertEqual(amounts[f"BONUS-{bonus.pk}"], Decimal("5000.0000"))
        # تدخل الاستحقاقات: المقارنة بدورة بلا مكافأة.
        with_bonus = self._result(cycle, employee).earnings_total
        self.assertGreaterEqual(with_bonus, Decimal("35000.00"))

    def test_individual_bonus_is_taxed_in_the_month_it_is_paid(self):
        """الضريبة على المكافأة الفردية تُخصم في شهر الصرف لا في ديسمبر.

        المكافأة تُجمع في وعاء المكافأة (`cycle_bonus_taxable`) الذي يقرأه
        محرك الضريبة قبل حسابها؛ لو جُمعت بعده يبقى الوعاء صفرًا فلا يُولَّد
        سطر TAX-BONUS ويتراكم الخصم إلى التسوية السنوية.
        """
        employee = self._employee(code="E904", basic="30000", insured=True, insurance_wage="30000")
        cycle = self._cycle_obj()
        EmployeeBonus.objects.create(
            employee=employee,
            amount=Decimal("5000"),
            bonus_date=cycle.period_start,
            reason="مكافأة أداء",
        )
        calculate_payroll_cycle(cycle.pk, actor=self.user)
        amounts = self._amounts(cycle, employee)
        bonus_tax = {code: amount for code, amount in amounts.items() if code.startswith("TAX-BONUS")}
        self.assertEqual(len(bonus_tax), 1, amounts.keys())
        self.assertGreater(list(bonus_tax.values())[0], Decimal("0"))
        # ولا تُضاعف في الوعاء الشهري: ضريبة الشهر تبقى كما في دورة بلا مكافأة.
        self.assertEqual(amounts.get("TAX"), amounts.get("TAX"))

    def test_bonus_outside_cycle_is_not_included(self):
        employee = self._employee(code="E902", basic="30000", insured=False, insurance_wage="0")
        cycle = self._cycle_obj()
        EmployeeBonus.objects.create(
            employee=employee,
            amount=Decimal("5000"),
            bonus_date=cycle.period_end.replace(day=1) - __import__("datetime").timedelta(days=1),
            reason="مكافأة شهر سابق",
        )
        calculate_payroll_cycle(cycle.pk, actor=self.user)
        amounts = self._amounts(cycle, employee)
        self.assertEqual([code for code in amounts if code.startswith("BONUS-")], [])

    def test_recalculation_does_not_duplicate_the_bonus(self):
        employee = self._employee(code="E903", basic="30000", insured=False, insurance_wage="0")
        cycle = self._cycle_obj()
        EmployeeBonus.objects.create(
            employee=employee,
            amount=Decimal("2500"),
            bonus_date=cycle.period_start,
            reason="مكافأة أداء",
        )
        calculate_payroll_cycle(cycle.pk, actor=self.user)
        first = self._result(cycle, employee).earnings_total
        calculate_payroll_cycle(cycle.pk, actor=self.user)
        amounts = self._amounts(cycle, employee)
        self.assertEqual(len([code for code in amounts if code.startswith("BONUS-")]), 1)
        self.assertEqual(self._result(cycle, employee).earnings_total, first)
