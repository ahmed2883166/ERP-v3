"""حدود المبلغ: أس كبير («1e50») كان يرجع 500 لا 400.

في `save_grid` كان `amount.quantize(Decimal("0.01"))` يُنفَّذ قبل فحص
`MAX_BUDGET_AMOUNT` وبره `try/except`؛ و`Decimal("1e50").quantize(...)`
يخرج عن دقة سياق Decimal فيرمي `InvalidOperation` = خطأ 500 للمستخدم.
الحد الأقصى يُفحص الآن قبل quantize، والرسالة عربية 400 كبقية أخطاء الصفوف.
نفس الترتيب في مُسلسل السطر القياسي.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from budgets.models import MAX_BUDGET_AMOUNT, BudgetLine
from budgets.tests import make_company
from core.services import create_fiscal_year

LINES_URL = "/api/budgets/lines/"
GRID_URL = "/api/budgets/lines/save-grid/"


class AmountBoundsTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.fy = create_fiscal_year(self.company, 2026)
        self.expense = get_account(self.company, "6000")

    def _grid(self, amount):
        return self.client.post(
            GRID_URL,
            {"fiscal_year": self.fy.pk, "lines": [{"account": "6000", "month": 1, "amount": amount}]},
            format="json",
        )

    def _create(self, amount):
        return self.client.post(
            LINES_URL,
            {"fiscal_year": self.fy.pk, "account": self.expense.pk, "month": 1, "amount": amount},
            format="json",
        )

    def _assert_rejected(self, resp):
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(BudgetLine.objects.filter(company=self.company, fiscal_year=self.fy).exists())

    def test_huge_exponent_is_a_400_not_a_500(self):
        self._assert_rejected(self._grid("1e50"))

    def test_huge_exponent_row_message_names_the_row(self):
        resp = self._grid("1e50")

        self.assertIn("الصف 1", str(resp.data["detail"]))

    def test_tiny_exponent_is_rejected_for_decimals(self):
        self._assert_rejected(self._grid("1e-50"))

    def test_non_finite_amounts_are_rejected(self):
        for amount in ("NaN", "Infinity", "-Infinity"):
            with self.subTest(amount=amount):
                self._assert_rejected(self._grid(amount))

    def test_more_than_two_decimals_is_rejected(self):
        self._assert_rejected(self._grid("10.001"))

    def test_max_amount_is_accepted(self):
        resp = self._grid(str(MAX_BUDGET_AMOUNT))

        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["saved"], 1)
        self.assertEqual(BudgetLine.objects.get(company=self.company, fiscal_year=self.fy).amount, MAX_BUDGET_AMOUNT)

    def test_above_max_amount_is_rejected(self):
        self._assert_rejected(self._grid(str(MAX_BUDGET_AMOUNT + Decimal("0.01"))))

    def test_standard_line_create_rejects_huge_exponent(self):
        self._assert_rejected(self._create("1e50"))

    def test_standard_line_create_accepts_max_amount(self):
        resp = self._create(str(MAX_BUDGET_AMOUNT))

        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["amount"]), MAX_BUDGET_AMOUNT)
