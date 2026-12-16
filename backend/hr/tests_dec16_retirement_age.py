"""سن التقاعد المعتمد في قواعد الشركة داخل مكافأة نهاية الخدمة — بند ٤/١٠.

كان الحساب يستخدم ٦٠ ثابتة فيتجاهل «سن التقاعد المعتمد» المضبوط في
مجموعة قواعد الشركة (٦٠ أو ٦١)، فيحسب مكافأة م172 على سن غير سن العميل.
"""

import datetime
from decimal import Decimal

from hr.services import company_retirement_age, end_of_service_amount
from hr.tests import HrTestBase


class RetirementAgeTests(HrTestBase):
    def _employee_born(self, birth):
        employee = self._employee(code="EOS-AGE", basic="10000", hire="2020-01-01")
        employee.birth_date = birth
        employee.save(update_fields=["birth_date"])
        return employee

    def _set_age(self, age):
        self.ruleset.retirement_age = age
        self.ruleset.save(update_fields=["retirement_age"])
        self.assertEqual(company_retirement_age(self.company), age)

    def test_retirement_age_60_counts_service_after_sixty(self):
        self._set_age(60)
        employee = self._employee_born(datetime.date(1965, 1, 1))
        calc = end_of_service_amount(
            employee,
            end_date=datetime.date(2026, 1, 1),
            salary=Decimal("10000"),
            reason="retirement",
        )
        # بلوغ ٦٠ في 2025-01-01: سنة خدمة بعد التقاعد = نصف شهر.
        self.assertEqual(calc["months_due"], "0.50")
        self.assertEqual(calc["amount"], "5000.00")
        self.assertIn("60", calc["rule"])

    def test_retirement_age_61_counts_service_after_sixty_one(self):
        self._set_age(61)
        employee = self._employee_born(datetime.date(1965, 1, 1))
        calc = end_of_service_amount(
            employee,
            end_date=datetime.date(2026, 1, 1),
            salary=Decimal("10000"),
            reason="retirement",
        )
        # بلوغ ٦١ في 2026-01-01 = تاريخ الانتهاء: لا مدة بعد التقاعد.
        self.assertEqual(calc["months_due"], "0.00")
        self.assertEqual(calc["amount"], "0.00")
        self.assertIn("61", calc["rule"])

    def test_no_ruleset_falls_back_to_sixty(self):
        """بلا قواعد مسجّلة يبقى الافتراضي 60 — نفس افتراضي PayrollRuleSet."""
        from hr.models import PayrollRuleSet

        PayrollRuleSet.objects.filter(company=self.company).delete()
        self.assertEqual(company_retirement_age(self.company), 60)
