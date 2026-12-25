"""ربط قواعد الاستقطاع بالمحرك.

- القاعدة اليدوية تولّد سطر استقطاع لمن تنطبق عليه محاورها، وتخصم من الصافي.
- غير المنطبق عليه (مؤمَّن فقط لغير مؤمَّن، نوع عقد مختلف) لا يأخذ السطر.
- الاستثناء الفردي (إسناد صريح للبند) يغلب القاعدة.
- القاعدة النظامية تُحسب دايمًا ولا تُوقف من الشاشة (رفض صريح).
- «ساعات × أجر الساعة» لا تُولَّد آليًا: الحضور ليس مصدر خصم تلقائي.
"""

from decimal import Decimal

from hr.models import (
    DeductionRule,
    Employee,
    EmployeeComponent,
    PayrollCycle,
    PayrollComponent,
    PayrollResult,
)
from hr.services import calculate_payroll_cycle
from hr.tests import HrTestBase


class DeductionRuleEngineTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self.employee = self._employee(code="DR1", basic="10000", insured=False, insurance_wage="0")
        self.cycle_id = self._cycle()
        self.cycle = PayrollCycle.objects.get(pk=self.cycle_id)
        self.component = PayrollComponent.objects.create(
            company=self.company,
            code="DED-ADMIN",
            name_ar="خصم إداري",
            kind=PayrollComponent.Kind.DEDUCTION,
            method=PayrollComponent.Method.FIXED,
            default_value=Decimal("0"),
        )

    def _rule(self, **kwargs):
        body = dict(
            company=self.company,
            component=self.component,
            name_ar="خصم إداري",
            source="manual",
            method="fixed",
            value=Decimal("250"),
        )
        body.update(kwargs)
        return DeductionRule.objects.create(**body)

    def _result(self):
        return PayrollResult.objects.get(cycle_id=self.cycle_id, employee=self.employee)

    def test_manual_fixed_rule_generates_deduction_line(self):
        rule = self._rule()
        calculate_payroll_cycle(self.cycle_id, actor=self.user)
        result = self._result()
        line = result.lines.get(code_snapshot=f"DRULE-{rule.pk}")
        self.assertEqual(line.amount, Decimal("250.0000"))
        # 8,937.50 = 10,000 أساسي − 250 خصم القاعدة − 812.50 ضريبة شهرية
        # (غير مؤمّن، الوعاء السنوي 100,000 → 9,750 ÷ 12).
        self.assertEqual(result.net_pay, Decimal("8937.5000"))

    def test_percent_rule_uses_basic_salary(self):
        rule = self._rule(method="percent_basic", value=Decimal("5"))
        calculate_payroll_cycle(self.cycle_id, actor=self.user)
        line = self._result().lines.get(code_snapshot=f"DRULE-{rule.pk}")
        self.assertEqual(line.amount, Decimal("500.0000"))

    def test_insured_only_rule_skips_uninsured_employee(self):
        rule = self._rule(insured_only=True)
        calculate_payroll_cycle(self.cycle_id, actor=self.user)
        self.assertFalse(self._result().lines.filter(code_snapshot=f"DRULE-{rule.pk}").exists())

    def test_contract_type_rule_skips_other_contracts(self):
        # الموظف من الـhelper بلا نوع عقد فيأخذ افتراضي الموديل «دائم»، فيطابق
        # قاعدة «permanent» ويسقط التست على نفسه. نوعه هنا «محدد المدة» فعليًا
        # مختلف عن نوع القاعدة، فالسطر يُستبعد بالفلتر وحده.
        self.employee.contract_type = Employee.ContractType.FIXED
        self.employee.save(update_fields=("contract_type",))
        rule = self._rule(contract_type="permanent")
        calculate_payroll_cycle(self.cycle_id, actor=self.user)
        self.assertFalse(self._result().lines.filter(code_snapshot=f"DRULE-{rule.pk}").exists())

    def test_individual_exception_wins_over_rule(self):
        rule = self._rule()
        EmployeeComponent.objects.create(
            employee=self.employee,
            component=self.component,
            value=Decimal("50"),
            effective_from=self.cycle.period_start,
            is_active=True,
        )
        calculate_payroll_cycle(self.cycle_id, actor=self.user)
        self.assertFalse(self._result().lines.filter(code_snapshot=f"DRULE-{rule.pk}").exists())

    def test_hours_rate_rule_is_not_generated_automatically(self):
        rule = self._rule(method="hours_rate", value=None)
        calculate_payroll_cycle(self.cycle_id, actor=self.user)
        self.assertFalse(self._result().lines.filter(code_snapshot=f"DRULE-{rule.pk}").exists())

    def test_inactive_rule_is_not_applied(self):
        rule = self._rule(is_active=False)
        calculate_payroll_cycle(self.cycle_id, actor=self.user)
        self.assertFalse(self._result().lines.filter(code_snapshot=f"DRULE-{rule.pk}").exists())

    def test_system_rule_cannot_be_deactivated(self):
        system_rule = self._rule(is_system=True, source="auto", method="system", value=None, name_ar="تأمينات الموظف")
        resp = self.client.patch(f"/api/hr/deduction-rules/{system_rule.pk}/", {"is_active": False}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        system_rule.refresh_from_db()
        self.assertTrue(system_rule.is_active)
