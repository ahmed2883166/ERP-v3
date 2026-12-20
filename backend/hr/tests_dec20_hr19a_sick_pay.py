"""HR-19أ: أجر الإجازة المرضية بشرائح القانون (٧٥٪ / ٨٥٪ / بلا أجر).

قبل الإصلاح: المرضية بلا سقف وبلا أثر على المرتب — الموظف يأخذ أجره كاملًا
عن أي عدد أيام مرضية، فلا فرق بين ٥ أيام و٢٠٠ يوم.
بعد الإصلاح: أول ٩٠ يوم عمل مرضية بأجر ٧٥٪، والـ٩٠ التالية بـ٨٥٪، وبعدها
بلا أجر، والفرق يُستقطع في المرتب بسطر «استقطاع إجازة مرضية».
"""

from datetime import date, timedelta
from decimal import Decimal

from hr.models import LeaveRequest, PayrollResult
from hr.services import sick_leave_pay_split

from .tests import HrTestBase


class SickPaySplitTests(HrTestBase):
    def _sick(self, employee, start, days):
        LeaveRequest.objects.create(
            employee=employee,
            kind=LeaveRequest.Kind.SICK,
            start_date=start,
            end_date=start + timedelta(days=days - 1),
            days=Decimal(days),
            status=LeaveRequest.Status.APPROVED,
        )

    def test_days_within_ninety_are_paid_at_seventy_five(self):
        employee = self._employee()
        self._sick(employee, date(2027, 3, 1), 10)
        split = sick_leave_pay_split(employee, date(2027, 3, 1), date(2027, 3, 31))
        self.assertGreater(split["days_first"], Decimal("0"))
        self.assertEqual(split["days_second"], Decimal("0"))
        self.assertEqual(split["days_unpaid"], Decimal("0"))
        self.assertEqual(split["first_rate"], Decimal("0.75"))

    def test_days_beyond_ninety_fall_in_the_eighty_five_bracket(self):
        employee = self._employee()
        # ١٤٠ يومًا تقويمية ≈ ١٢٠ يوم عمل: ٩٠ في الأولى والباقي في الثانية.
        self._sick(employee, date(2027, 1, 1), 140)
        split = sick_leave_pay_split(employee, date(2027, 1, 1), date(2027, 6, 30))
        self.assertEqual(split["days_first"], Decimal("90"))
        self.assertGreater(split["days_second"], Decimal("0"))
        self.assertEqual(split["days_unpaid"], Decimal("0"))
        self.assertEqual(split["second_rate"], Decimal("0.85"))

    def test_days_beyond_one_hundred_eighty_are_unpaid(self):
        employee = self._employee()
        # ٢٦٠ يومًا تقويمية ≈ ٢٢٠ يوم عمل: ٩٠ + ٩٠ وباقي بلا أجر.
        self._sick(employee, date(2027, 1, 1), 260)
        split = sick_leave_pay_split(employee, date(2027, 1, 1), date(2027, 10, 31))
        self.assertEqual(split["days_first"], Decimal("90"))
        self.assertEqual(split["days_second"], Decimal("90"))
        self.assertGreater(split["days_unpaid"], Decimal("0"))

    def test_payroll_deducts_the_unpaid_share(self):
        employee = self._employee(basic="30000", insurance_wage="30000")
        self._sick(employee, date(2027, 1, 1), 20)
        cycle_id = self._cycle()
        self._run_cycle_to(cycle_id, "calculated")
        result = PayrollResult.objects.get(cycle_id=cycle_id, employee=employee)
        line = result.lines.get(code_snapshot="SICK-DED")
        expected = Decimal(line.calculation_snapshot["days_first"]) * Decimal("1000") * Decimal("0.25")
        self.assertEqual(line.amount, expected)
        self.assertGreater(line.amount, Decimal("0"))
