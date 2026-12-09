"""BG-02 وBG-03: تحقق مسلسل سطر الموازنة.

قبل الإصلاح كان month=13 يصل إلى قيد ck_budget_month_range والسطر المكرر
إلى unique_together، فيخرج IntegrityError = خطأ 500 بدل رسالة عربية؛
وكان المبلغ السالب مقبولًا في المسلسل بينما حفظ الشبكة يرفضه.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from budgets.models import BudgetLine
from budgets.tests import make_company
from core.services import create_fiscal_year


class BudgetLineValidationTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.fy = create_fiscal_year(self.company, datetime.date.today().year)
        self.expense = get_account(self.company, "6000")

    def _create_line(self, **overrides):
        body = {
            "fiscal_year": self.fy.pk,
            "account": self.expense.pk,
            "month": 1,
            "amount": "100",
        }
        body.update(overrides)
        return self.client.post("/api/budgets/lines/", body, format="json")

    # ---------- BG-02 ----------

    def test_month_out_of_range_is_arabic_400(self):
        for month in (13, 0, -1):
            resp = self._create_line(month=month)
            self.assertEqual(resp.status_code, 400, (month, resp.content))
            self.assertIn("month", resp.data)
            self.assertIn("1", str(resp.data["month"][0]))
            self.assertIn("12", str(resp.data["month"][0]))
            self.assertNotIn("ck_budget_month_range", str(resp.content))
        self.assertFalse(BudgetLine.objects.filter(company=self.company).exists())

    def test_duplicate_line_is_arabic_400(self):
        self.assertEqual(self._create_line().status_code, 201)
        resp = self._create_line()
        self.assertEqual(resp.status_code, 400, resp.content)
        message = str(resp.data)
        self.assertIn("يوجد سطر موازنة لنفس الحساب والشهر", message)
        self.assertNotIn("unique", message.lower())
        self.assertEqual(BudgetLine.objects.filter(company=self.company).count(), 1)

    def test_updating_the_same_line_is_not_a_false_duplicate(self):
        resp = self._create_line()
        self.assertEqual(resp.status_code, 201)
        line_id = resp.data["id"]
        resp = self.client.patch(f"/api/budgets/lines/{line_id}/", {"amount": "250.00"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["amount"], "250.00")

    # ---------- BG-03 ----------

    def test_negative_amount_rejected_like_save_grid(self):
        resp = self._create_line(amount="-100.00")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("صفرًا أو أكبر", str(resp.data["amount"]))
        self.assertFalse(BudgetLine.objects.filter(company=self.company).exists())

    def test_amount_over_the_column_limit_rejected(self):
        resp = self._create_line(amount="99999999999999.99")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("amount", resp.data)

    def test_three_decimal_places_rejected(self):
        resp = self._create_line(amount="10.005")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("amount", resp.data)

    def test_zero_amount_is_accepted(self):
        resp = self._create_line(amount="0")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(BudgetLine.objects.get(pk=resp.data["id"]).amount, Decimal("0.00"))
