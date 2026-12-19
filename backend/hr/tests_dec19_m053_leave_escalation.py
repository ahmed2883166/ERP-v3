"""بند M-053 (مراجعة 18/12) — استحقاق الإجازة ثابت ٢١ بلا تصاعد خدمة.

قانون العمل ١٢/٢٠٠٣ م٤٧: الإجازة السنوية ٢١ يومًا، وتصبح ٣٠ بعد إتمام
عشر سنوات خدمة أو بلوغ سن الخمسين. الرقم كان ثابتًا في سياسة الشركة،
فموظف بخمسة عشر عامًا يأخذ استحقاق أول سنة، وبدل الإجازة في نهاية الخدمة
يُحسب على ٢١ عن كل سنة.

بعد الإصلاح: العتبة والأيام والسن في سياسة الشركة (١٠/٣٠/٥٠ افتراضيًا)،
وسنة إتمام العتبة تُقسَّم بالأيام بين الاستحقاقين، ورصيد نهاية الخدمة
يُقيَّم سنةً بسنة.
"""

import datetime
from decimal import Decimal

from hr.services import accumulated_annual_leave, leave_balance, leave_policy_for
from hr.tests import HrTestBase

YEAR = 2026


class LeaveEscalationTests(HrTestBase):
    def _annual(self, employee):
        return Decimal(leave_balance(employee, YEAR)["balances"]["annual"]["entitlement"])

    def test_veteran_gets_thirty_days(self):
        employee = self._employee(code="E-VET", basic="9000", insured=False, insurance_wage="0", hire="2010-01-01")
        self.assertEqual(self._annual(employee), Decimal("30.00"))

    def test_junior_stays_at_twenty_one(self):
        employee = self._employee(code="E-JUN", basic="9000", insured=False, insurance_wage="0", hire="2020-01-01")
        self.assertEqual(self._annual(employee), Decimal("21.00"))

    def test_year_of_the_tenth_anniversary_is_split_by_days(self):
        # تعيين ١ يوليو ٢٠١٦: العشر سنوات تتم ١ يوليو ٢٠٢٦.
        # ٢٠٢٦ = ٣٦٥ يومًا، منها ١٨١ قبل الإتمام و١٨٤ بعده.
        employee = self._employee(code="E-SPL", basic="9000", insured=False, insurance_wage="0", hire="2016-07-01")
        expected = (Decimal("21") * 181 + Decimal("30") * 184) / Decimal("365")
        self.assertEqual(self._annual(employee), expected.quantize(Decimal("0.01")))
        self.assertEqual(self._annual(employee), Decimal("25.54"))

    def test_age_fifty_escalates_without_ten_years_of_service(self):
        employee = self._employee(code="E-AGE", basic="9000", insured=False, insurance_wage="0", hire="2020-01-01")
        employee.birth_date = datetime.date(1975, 5, 1)
        employee.save(update_fields=["birth_date"])
        self.assertEqual(self._annual(employee), Decimal("30.00"))

    def test_policy_threshold_zero_keeps_the_flat_entitlement(self):
        employee = self._employee(code="E-FLAT", basic="9000", insured=False, insurance_wage="0", hire="2010-01-01")
        policy = leave_policy_for(self.company)
        policy.long_service_years = 0
        policy.save(update_fields=["long_service_years"])
        self.assertEqual(self._annual(employee), Decimal("21.00"))

    def test_accumulated_leave_escalates_service_year_by_service_year(self):
        # ١٧ سنة خدمة كاملة (٢٠١٠ ← ٢٠٢٦): عشر سنوات × ٢١ + سبع × ٣٠.
        employee = self._employee(code="E-ACC", basic="9000", insured=False, insurance_wage="0", hire="2010-01-01")
        self.assertEqual(
            accumulated_annual_leave(employee, datetime.date(2026, 12, 31)),
            Decimal("420.00"),
        )

    def test_accumulated_leave_keeps_the_partial_year_fraction(self):
        # ١٠ سنوات و٦ أشهر بالضبط: ١٠ × ٢١ + نصف سنة بالاستحقاق الأعلى.
        employee = self._employee(code="E-PART", basic="9000", insured=False, insurance_wage="0", hire="2016-07-01")
        balance = accumulated_annual_leave(employee, datetime.date(2026, 12, 31))
        self.assertGreater(balance, Decimal("210"))
        self.assertLess(balance, Decimal("240"))
