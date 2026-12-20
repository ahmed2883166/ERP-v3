"""حذف حساب له سطر موازنة مرفوض — لا يُمحى تاريخ موازنة سنوات سابقة (BG-11)."""

from decimal import Decimal

from django.test import TestCase
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.test import APIClient

from accounting.services import get_account
from budgets.models import BudgetLine
from budgets.tests import make_company
from core.services import create_fiscal_year


class BudgetAccountDeleteTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.fy = create_fiscal_year(self.company, 2026)
        self.expense = get_account(self.company, "6000")

    def _delete(self, account):
        return self.client.delete(f"/api/accounting/accounts/{account.pk}/")

    def test_account_with_a_budget_line_cannot_be_deleted(self):
        BudgetLine.objects.create(
            company=self.company, fiscal_year=self.fy, account=self.expense, month=1, amount=Decimal("1000")
        )

        response = self._delete(self.expense)

        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("موازنة", str(response.data))
        self.assertTrue(BudgetLine.objects.filter(account=self.expense).exists())

    def test_model_delete_refuses_on_every_path_not_only_the_api(self):
        # الحماية في الموديل نفسه: سكربت أو أدمن أو view مستقبلي يحذف الحساب
        # مباشرة يقع على نفس الرسالة العربية، لا على ProtectedError كـ500.
        BudgetLine.objects.create(
            company=self.company, fiscal_year=self.fy, account=self.expense, month=2, amount=Decimal("500")
        )

        with self.assertRaises(DRFValidationError) as caught:
            self.expense.delete()

        self.assertIn("موازنة", str(caught.exception.detail))
        self.assertTrue(type(self.expense).objects.filter(pk=self.expense.pk).exists())

    def test_account_without_budget_lines_can_still_be_deleted(self):
        # حارس الحذف لا يوسّع: حساب بلا موازنة ولا قيود ولا فروع يُحذف كالمعتاد.
        from accounting.models import ChartOfAccount

        spare = ChartOfAccount.objects.create(company=self.company, code="6999", name_ar="حساب تجريبي", kind="expense")

        response = self._delete(spare)

        self.assertIn(response.status_code, (200, 204), response.content)
