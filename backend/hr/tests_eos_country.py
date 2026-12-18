"""HR-01: مكافأة نهاية الخدمة حسب الدولة وسبب الانتهاء.

السعودية م84/85، ومصر قانون 14/2025 (م154/172، ولا مكافأة عامة).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from hr.services import end_of_service_amount
from hr.tests_leftovers import make_company, make_employee

# آخر يوم خدمة (شاملًا). 2025-12-31 هو نهاية السنة الخامسة بالضبط لمن
# عُيّن 2021-01-01: تاريخ 2026-01-01 بعده صار «5 سنوات + يوم» بعد تصحيح
# احتساب يوم النهاية، فتغيّرت شريحة الاستقالة (ثلث ← ثلثين) بلا داعٍ.
END = datetime.date(2025, 12, 31)


class SaudiEosTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company(country="SA")

    def _amount(self, hire, reason, salary="10000"):
        emp = make_employee(self.company, self.branch, code=f"E{hire}{reason}", hire=hire, salary=salary)
        return end_of_service_amount(emp, end_date=END, reason=reason)

    def test_termination_full_half_then_full(self):
        # 8 سنوات إنهاء: 5×0.5 + 3×1 = 5.5 شهر × 10000.
        result = self._amount("2018-01-01", "termination")
        self.assertEqual(result["amount"], "55000.00")
        self.assertEqual(result["months_due"], "5.50")

    def test_resignation_under_two_years_zero(self):
        result = self._amount("2025-01-01", "resignation")
        self.assertEqual(result["amount"], "0.00")

    def test_resignation_five_years_one_third(self):
        # 5 سنوات: أساس 2.5 شهر، الاستقالة ثلثه = 8333.33.
        result = self._amount("2021-01-01", "resignation")
        self.assertEqual(result["amount"], "8333.33")

    def test_resignation_seven_years_two_thirds(self):
        # 7 سنوات: أساس 4.5 شهر × 10000 = 45000، ثلثاه 30000.
        result = self._amount("2019-01-01", "resignation")
        self.assertEqual(result["amount"], "30000.00")

    def test_resignation_ten_years_full(self):
        # 10 سنوات: 2.5 + 5 = 7.5 شهر كاملة.
        result = self._amount("2016-01-01", "resignation")
        self.assertEqual(result["amount"], "75000.00")

    def test_partial_year_pro_rata_on_termination(self):
        # نصف سنة تقريبًا إنهاء: مكافأة تناسبية لا صفر.
        result = self._amount("2025-07-01", "termination")
        self.assertGreater(Decimal(result["amount"]), Decimal("0"))


class EgyptEosTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company(country="EG")

    def _emp(self, hire="2018-01-01", salary="10000", **extra):
        return make_employee(self.company, self.branch, code="E001", hire=hire, salary=salary, **extra)

    def test_resignation_and_contract_end_no_statutory_gratuity(self):
        emp = self._emp()
        for reason in ("resignation", "contract_end"):
            result = end_of_service_amount(emp, end_date=END, reason=reason)
            self.assertEqual(result["amount"], "0.00", reason)

    def test_retirement_post_sixty_only(self):
        # ميلاد 1961-01-01: الستون في 2021-01-01 (آخر يوم قبل التقاعد)،
        # ومدة ما بعد التقاعد تبدأ 2021-01-02 حتى 2025-12-31 = 4 سنوات
        # و364 يومًا = 4.9973 سنة × نصف شهر (م172)، لا كل الخدمة من 2018.
        emp = self._emp(birth_date=datetime.date(1961, 1, 1))
        result = end_of_service_amount(emp, end_date=END, reason="retirement")
        self.assertEqual(result["amount"], "24986.30")
        self.assertEqual(result["months_due"], "2.50")

    def test_retirement_without_birth_date_zero_with_rule(self):
        emp = self._emp()
        result = end_of_service_amount(emp, end_date=END, reason="retirement")
        self.assertEqual(result["amount"], "0.00")
        self.assertIn("172", result["rule"])

    def test_fixed_term_over_five_years_employer_termination_month_per_year(self):
        # عقد محدد 8 سنوات أنهاه صاحب العمل: 8 أشهر × 10000 (م154).
        emp = self._emp(contract_type="fixed")
        result = end_of_service_amount(emp, end_date=END, reason="termination")
        self.assertEqual(result["amount"], "80000.00")

    def test_permanent_termination_no_general_gratuity(self):
        emp = self._emp()
        result = end_of_service_amount(emp, end_date=END, reason="termination")
        self.assertEqual(result["amount"], "0.00")
