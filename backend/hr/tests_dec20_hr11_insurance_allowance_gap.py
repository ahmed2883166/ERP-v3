"""HR-11: بدل السكن (بدل مستمر) خارج أجر الاشتراك — تحذير بالفرق.

قبل الإصلاح: `insurance_wage_gap` يقارن أجر التأمين المعلن بالراتب الأساسي
وحده، فموظف أساسيه ٥٠٠٠ وأجر تأمينه ٥٠٠٠ وبدل سكنه ١٠٠٠ يمرّ بلا تحذير
رغم أن أجر الاشتراك يجب أن يشمل البدل المستمر، فيقل الاشتراك الشهري.
بعد الإصلاح: المقارنة بالأساسي + البدلات المستمرة السارية، والفرق يظهر.
"""

from decimal import Decimal

from hr.models import EmployeeComponent, PayrollComponent
from hr.services import insurance_wage_gap, money

from .tests import HrTestBase


class InsuranceAllowanceGapTests(HrTestBase):
    def _housing(self, employee, amount="1000"):
        component = PayrollComponent.objects.create(
            company=self.company,
            code="HOUSING",
            name_ar="بدل سكن",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.FIXED,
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

    def test_recurring_allowance_outside_insurance_wage_is_reported(self):
        employee = self._employee(basic="5000", insurance_wage="5000")
        self._housing(employee)
        gap = insurance_wage_gap(employee)
        self.assertIsNotNone(gap)
        self.assertEqual(gap["allowances"], money(Decimal("1000")))
        self.assertEqual(gap["expected_wage"], money(Decimal("6000")))
        self.assertEqual(gap["wage_gap"], money(Decimal("1000")))
        self.assertGreater(gap["monthly_gap"], Decimal("0"))

    def test_wage_covering_basic_and_allowances_has_no_warning(self):
        employee = self._employee(basic="5000", insurance_wage="6000")
        self._housing(employee)
        self.assertIsNone(insurance_wage_gap(employee))
