"""بند جديد — إيداع الخزينة لا يُرحَّل افتراضيًا على حساب إيراد.

قبل التعديل كان أي قبض بلا حساب مقابل يُرحَّل على 4200 «إيرادات أخرى»،
فيظهر الإيداع إيرادًا في قائمة الدخل ويضخّم الربح بمال ليس إيرادًا
(تحويل بين خزائن أو إيداع مالك). الآن الافتراضي حساب وسيط 2190 التزام (M-015)، واختيار
حساب إيراد مقابلًا يحتاج تأكيدًا صريحًا في الطلب.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from reports.services import income_statement
from retail.tests import make_company

from .models import TreasuryAccount, TreasuryTransaction
from .services import post_treasury_transaction


class DepositDefaultCounterpartTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق الفرع",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        self.today = datetime.date.today()

    def _balance(self, code):
        account = get_account(self.company, code)
        total = Decimal("0")
        for line in account.journal_lines.all():
            total += line.debit - line.credit
        return total

    def _receipt(self, amount="500", **kwargs):
        return post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal(amount),
            transaction_date=self.today,
            created_by=self.user,
            **kwargs,
        )

    def test_receipt_without_counterpart_lands_on_intermediary_account(self):
        self._receipt()
        self.assertEqual(self._balance("2190"), Decimal("-500.00"))
        # المبلغ انتقل للحساب الالتزام، ولم يتكرر على 1990 (أصل).
        self.assertEqual(self._balance("1990"), Decimal("0.00"))
        # لا شيء على حسابات الإيراد: الإيداع ليس إيرادًا.
        self.assertEqual(self._balance("4200"), Decimal("0.00"))
        self.assertEqual(self._balance("4000"), Decimal("0.00"))
        self.assertEqual(self._balance("1000"), Decimal("500.00"))

    def test_income_statement_has_no_revenue_from_a_plain_deposit(self):
        self._receipt("1200")
        income = income_statement(self.company, self.today, self.today)
        self.assertEqual(Decimal(income["revenue"]), Decimal("0.00"))
        self.assertEqual(Decimal(income["net_income"]), Decimal("0.00"))

    def test_payment_default_stays_on_general_expense(self):
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.PAYMENT,
            amount=Decimal("100"),
            transaction_date=self.today,
            created_by=self.user,
            confirm_negative_treasury=True,
        )
        self.assertEqual(self._balance("6000"), Decimal("100.00"))

    def test_explicit_revenue_counterpart_is_still_allowed(self):
        self._receipt(counterpart_account=get_account(self.company, "4200"))
        self.assertEqual(self._balance("4200"), Decimal("-500.00"))
        self.assertEqual(self._balance("2190"), Decimal("0.00"))


class DepositRevenueCounterpartApiTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق الفرع",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.revenue = get_account(self.company, "4200")
        self.today = datetime.date.today().isoformat()

    def _post(self, **extra):
        body = {
            "company": self.company.pk,
            "treasury_account": self.cash.pk,
            "kind": "RECEIPT",
            "amount": "300",
            "transaction_date": self.today,
        }
        body.update(extra)
        return self.client.post("/api/treasury/transactions/", body, format="json")

    def test_revenue_counterpart_without_confirmation_is_rejected(self):
        response = self._post(counterpart_account=self.revenue.pk)
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("حساب إيراد", str(response.data))
        self.assertFalse(TreasuryTransaction.objects.exists())

    def test_revenue_counterpart_with_confirmation_posts(self):
        response = self._post(counterpart_account=self.revenue.pk, confirm_revenue_counterpart=True)
        self.assertEqual(response.status_code, 201, response.content)

    def test_plain_receipt_uses_intermediary_account_via_api(self):
        response = self._post()
        self.assertEqual(response.status_code, 201, response.content)
        txn = TreasuryTransaction.objects.get()
        self.assertEqual(txn.counterpart_account.code, "2190")
