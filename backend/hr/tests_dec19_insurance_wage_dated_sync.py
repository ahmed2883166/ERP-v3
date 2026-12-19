"""أجر التأمين بتاريخ: المزامنة السنوية تسجّل حدثًا، وإعادة احتساب شهر قديم
تقرأ الأجر الساري وقتها (تقرير HR خمس سنوات — بند عالٍ).

قبل: `sync_insurance_wage_with_basic` كانت تكتب `employee.insurance_wage`
مباشرة بلا حدث ولا تاريخ، فإعادة احتساب شهر قديم تأخذ أجر اليوم، والزيادة
المستقبلية لا تُزامن عند حلولها.
"""

import datetime
from decimal import Decimal

from hr.models import EmployeeInsuranceEvent
from hr.services import insurance_base_for_period, sync_insurance_wage_with_basic
from hr.tests import HrTestBase

MARCH_2027 = (datetime.date(2027, 3, 1), datetime.date(2027, 3, 31))
JULY_2027 = (datetime.date(2027, 7, 1), datetime.date(2027, 7, 31))


class InsuranceWageSyncDatedTests(HrTestBase):
    def _insured(self, code="E-DATE", wage="10000", basic="10000"):
        employee = self._employee(code=code, basic=basic, insured=True, insurance_wage=wage, hire="2026-01-01")
        company = employee.company
        company.insurance_wage_policy = "auto"
        company.insurance_review_month = 7
        company.save(update_fields=["insurance_wage_policy", "insurance_review_month"])
        return employee

    def _raise_basic(self, employee, amount):
        """الطريق المعتمد: تغيير الراتب عبر الخدمة (السجل append-only)."""
        from hr.services import change_employee_salary

        change_employee_salary(
            employee,
            Decimal(amount),
            datetime.date(2027, 7, 1),
            "RAISE",
            reason="زيادة سنوية",
            actor=self.user,
        )
        employee.refresh_from_db()

    def test_the_sync_records_a_dated_event(self):
        employee = self._insured(wage="10000", basic="20000")
        self.assertTrue(sync_insurance_wage_with_basic(employee, effective_date=datetime.date(2027, 7, 1)))
        event = employee.insurance_events.filter(action=EmployeeInsuranceEvent.Action.WAGE_CHANGE).first()
        self.assertIsNotNone(event, "المزامنة كتبت الحقل بلا حدث — التاريخ ضاع")
        self.assertEqual(event.event_date, datetime.date(2027, 7, 1))
        self.assertEqual(Decimal(str(event.insurance_wage_snapshot)), Decimal("20000.00"))

    def test_recalculating_an_old_month_uses_the_wage_of_that_month(self):
        employee = self._insured(wage="10000", basic="20000")
        sync_insurance_wage_with_basic(employee, effective_date=datetime.date(2027, 7, 1))
        employee.refresh_from_db()
        # أجر التأمين الحالي ٢٠٬٠٠٠، لكن مارس كان بـ١٠٬٠٠٠.
        self.assertEqual(Decimal(str(employee.insurance_wage)), Decimal("20000.00"))
        self.assertEqual(insurance_base_for_period(employee, *MARCH_2027), Decimal("10000.0000"))
        self.assertEqual(insurance_base_for_period(employee, *JULY_2027), Decimal("20000.0000"))

    def test_no_sync_outside_the_review_month(self):
        employee = self._insured(wage="10000", basic="20000")
        self.assertFalse(sync_insurance_wage_with_basic(employee, effective_date=datetime.date(2027, 3, 1)))
        self.assertEqual(insurance_base_for_period(employee, *MARCH_2027), Decimal("10000.0000"))
