"""بند ٥/٧ — نهاية الخدمة وبدل الإجازة على الأساسي فقط بلا بدلات ثابتة.

«الأجر» في قانون العمل المصري ١٢/٢٠٠٣ (وفي نظام العمل السعودي) يشمل
البدلات المستمرة. حساب المكافأة وبدل الإجازة على الأساسي وحده كان يخفض
المبلغ كلما زاد نصيب البدل الثابت من الأجر.
"""

import datetime
from decimal import Decimal

from hr.models import EmployeeComponent, PayrollComponent
from hr.services import eos_settlement_snapshot, fixed_allowances_for_date, last_wage_for_eos
from hr.tests import HrTestBase

END = datetime.date(2026, 12, 31)


class LastWageForEosTests(HrTestBase):
    def _employee_with_allowance(self, basic="9000", allowance="3000"):
        employee = self._employee(basic=basic, insurance_wage=basic, hire="2018-01-01")
        employee.contract_type = "fixed"
        employee.save(update_fields=["contract_type"])
        component = PayrollComponent.objects.create(
            company=self.company,
            code="HOUSING",
            name_ar="بدل سكن",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.FIXED,
            default_value=Decimal("0"),
        )
        EmployeeComponent.objects.create(
            employee=employee,
            component=component,
            value=Decimal(allowance),
            effective_from=datetime.date(2018, 1, 1),
        )
        return employee

    def test_last_wage_includes_fixed_allowances(self):
        employee = self._employee_with_allowance()
        self.assertEqual(fixed_allowances_for_date(employee, END), Decimal("3000.00"))
        self.assertEqual(last_wage_for_eos(employee, END), Decimal("12000.00"))

    def test_leave_allowance_is_computed_on_last_wage(self):
        employee = self._employee_with_allowance()
        snapshot = eos_settlement_snapshot(
            employee, termination_date=END, reason="termination", unused_leave_days=Decimal("5")
        )
        # 12,000 ÷ 30 × 5 = 2,000 (بالأساسي وحده كانت 1,500).
        self.assertEqual(snapshot["salary_snapshot"], Decimal("12000.00"))
        self.assertEqual(snapshot["unused_leave_amount"], Decimal("2000.00"))

    def test_end_of_service_gratuity_is_computed_on_last_wage(self):
        employee = self._employee_with_allowance()
        # عقد محدد المدة > 5 سنوات + إنهاء صاحب العمل: شهر عن كل سنة (م154).
        snapshot = eos_settlement_snapshot(employee, termination_date=END, reason="termination")
        # 8.9966 سنة × 12,000 = 107,958.93 (بالأساسي وحده كانت 80,969.20).
        self.assertEqual(snapshot["eos_amount"], Decimal("107958.93"))

    def test_expired_allowance_is_not_counted(self):
        employee = self._employee_with_allowance()
        EmployeeComponent.objects.filter(employee=employee).update(effective_to=datetime.date(2020, 1, 1))
        self.assertEqual(fixed_allowances_for_date(employee, END), Decimal("0.00"))
        self.assertEqual(last_wage_for_eos(employee, END), Decimal("9000.00"))
