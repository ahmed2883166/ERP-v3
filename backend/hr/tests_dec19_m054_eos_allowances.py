"""بند M-054 (مراجعة 18/12) — أجر نهاية الخدمة يستبعد البدلات النسبية المستمرة.

«الأجر» في قانون العمل يشمل البدلات المستمرة. الحساب كان يعدّ البدل
«مبلغًا ثابتًا» فقط، فبدل سكن ٢٥% من الأساسي — وهو مستمر كالثابت — كان
يخرج كله من أجر المكافأة ومن بدل الإجازة، فتقل المكافأة بنصيبه.
"""

import datetime
from decimal import Decimal

from hr.models import EmployeeComponent, PayrollComponent
from hr.services import (
    continuous_allowances_for_date,
    eos_settlement_snapshot,
    fixed_allowances_for_date,
    last_wage_for_eos,
)
from hr.tests import HrTestBase

HIRE = datetime.date(2018, 1, 1)
END = datetime.date(2026, 12, 31)


class ProportionalAllowanceTests(HrTestBase):
    def _employee(self, basic="9000", insurance_wage="9000"):
        employee = super()._employee(basic=basic, insurance_wage=insurance_wage, hire="2018-01-01")
        employee.contract_type = "fixed"
        employee.save(update_fields=["contract_type"])
        return employee

    def _percent_component(self, employee, code, percent, base="basic", effective_from=HIRE):
        component = PayrollComponent.objects.create(
            company=self.company,
            code=code,
            name_ar="بدل نسبي",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.PERCENT_BASIC,
            base=base,
            default_value=Decimal("0"),
        )
        EmployeeComponent.objects.create(
            employee=employee,
            component=component,
            value=Decimal(percent),
            effective_from=effective_from,
        )
        return component

    def test_percent_allowance_counts_as_continuous_allowance(self):
        employee = self._employee()
        self._percent_component(employee, "HOUSING_PCT", "25")
        # ٢٥% من ٩,٠٠٠ = ٢,٢٥٠
        self.assertEqual(continuous_allowances_for_date(employee, END), Decimal("2250.00"))
        self.assertEqual(last_wage_for_eos(employee, END), Decimal("11250.00"))
        # الثابت وحده لا يتغيّر: التقارير التي تفصله ما زالت تعطيه صفرًا.
        self.assertEqual(fixed_allowances_for_date(employee, END), Decimal("0.00"))

    def test_eos_gratuity_uses_the_proportional_allowance(self):
        employee = self._employee()
        self._percent_component(employee, "HOUSING_PCT", "25")
        snapshot = eos_settlement_snapshot(employee, termination_date=END, reason="termination")
        # ٩ سنوات × ١١,٢٥٠ = ١٠١,٢٥٠ (بالأساسي وحده كانت ٨١,٠٠٠).
        self.assertEqual(snapshot["salary_snapshot"], Decimal("11250.00"))
        self.assertEqual(snapshot["eos_amount"], Decimal("101250.00"))

    def test_insurance_wage_based_percent_uses_the_insured_wage(self):
        employee = self._employee(insurance_wage="12000")
        self._percent_component(employee, "TRANSPORT_PCT", "10", base="insurance_wage")
        self.assertEqual(continuous_allowances_for_date(employee, END), Decimal("1200.00"))

    def test_expired_proportional_allowance_is_not_counted(self):
        employee = self._employee()
        component = self._percent_component(employee, "HOUSING_PCT", "25")
        EmployeeComponent.objects.filter(employee=employee, component=component).update(
            effective_to=datetime.date(2020, 1, 1)
        )
        self.assertEqual(continuous_allowances_for_date(employee, END), Decimal("0.00"))
        self.assertEqual(last_wage_for_eos(employee, END), Decimal("9000.00"))

    def test_variable_components_stay_out_of_the_last_wage(self):
        employee = self._employee()
        per_day = PayrollComponent.objects.create(
            company=self.company,
            code="PER_DAY_ALLOWANCE",
            name_ar="بدل أيام",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.PER_DAY,
            default_value=Decimal("100"),
        )
        EmployeeComponent.objects.create(
            employee=employee,
            component=per_day,
            value=Decimal("100"),
            effective_from=HIRE,
        )
        self.assertEqual(last_wage_for_eos(employee, END), Decimal("9000.00"))
