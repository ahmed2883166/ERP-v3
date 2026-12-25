"""HR-12ج: البدل اليدوي المتكرر يدخل أجر نهاية الخدمة بعلامة صريحة.

قبل الإصلاح: `continuous_allowances_for_date` يقبل «مبلغ ثابت» و«نسبة من
الأساسي» فقط، فبدل يدوي ثابت متكرر يخرج من أجر نهاية الخدمة كله.
بعد الإصلاح: بند MANUAL معلَّم `is_recurring` يدخل بقيمته المسندة؛ غير
المعلَّم يبقى متغيّرًا خارج الأجر (لا تخمين من وجود قيمة).
"""

from datetime import date
from decimal import Decimal

from hr.models import EmployeeComponent, PayrollComponent
from hr.services import last_wage_for_eos, money

from .tests import HrTestBase


class ManualRecurringAllowanceTests(HrTestBase):
    def _manual(self, employee, *, recurring, amount="500"):
        component = PayrollComponent.objects.create(
            company=self.company,
            code="MOBILE",
            name_ar="بدل مواصلات",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.MANUAL,
            is_recurring=recurring,
            default_value=Decimal(amount),
        )
        EmployeeComponent.objects.create(
            employee=employee,
            component=component,
            value=Decimal(amount),
            effective_from=employee.hire_date,
            is_active=True,
        )
        return component

    def test_recurring_manual_allowance_enters_last_wage(self):
        employee = self._employee(basic="10000", insurance_wage="10000")
        self._manual(employee, recurring=True)
        self.assertEqual(last_wage_for_eos(employee, date(2026, 6, 1)), money(Decimal("10500")))

    def test_variable_manual_allowance_stays_out(self):
        employee = self._employee(basic="10000", insurance_wage="10000")
        self._manual(employee, recurring=False)
        self.assertEqual(last_wage_for_eos(employee, date(2026, 6, 1)), money(Decimal("10000")))
