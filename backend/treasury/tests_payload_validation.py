"""حركة خزينة وتحويل وعملة أجنبية: الحمولة تُفحص كمسلسل قبل الخدمة.

كان الـView يقرأ `request.data` مباشرة في الثلاثة: مبلغ نصي أو صفري يصل إلى
الخدمة، ونوع الحركة (قبض/صرف) غير مقيَّد بقائمة، والحساب المقابل وحساب
الخزينة بلا تضييق على شركة الطلب.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction


class TreasuryPayloadTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة خزينة")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="treasury_admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            name="البنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
        )
        # تمويل الصندوق: التحويل والحركة من رصيد صفر يردّان 409
        # (negative_treasury_confirmation_required) لا 201.
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("100000"),
            transaction_date=datetime.date.today(),
            description="تمويل",
            created_by=self.user,
        )
        self.today = str(datetime.date.today())

    def _txn(self, **overrides):
        body = {
            "treasury_account": self.cash.pk,
            "kind": "RECEIPT",
            "amount": "500",
            "transaction_date": self.today,
            "description": "قبض اختبار",
        }
        body.update(overrides)
        return self.client.post("/api/treasury/transactions/", body, format="json")

    def test_transaction_with_valid_payload(self):
        resp = self._txn()
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(TreasuryTransaction.objects.get(pk=resp.data["id"]).amount, Decimal("500"))

    def test_unknown_field_is_refused(self):
        resp = self._txn(bogus="x")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("bogus", resp.data)

    def test_invalid_kind_is_refused(self):
        resp = self._txn(kind="TRANSFER")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("kind", resp.data)

    def test_non_numeric_amount_is_refused(self):
        resp = self._txn(amount="كثير")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("amount", resp.data)

    def test_zero_amount_is_refused(self):
        resp = self._txn(amount="0")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("amount", resp.data)

    def test_transfer_to_same_account_is_refused(self):
        resp = self.client.post(
            "/api/treasury/transfers/",
            {
                "from_account": self.cash.pk,
                "to_account": self.cash.pk,
                "amount": "100",
                "transfer_date": self.today,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("to_account", resp.data)

    def test_transfer_with_valid_payload(self):
        resp = self.client.post(
            "/api/treasury/transfers/",
            {
                "from_account": self.cash.pk,
                "to_account": self.bank.pk,
                "amount": "100",
                "transfer_date": self.today,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_fx_requires_exchange_rate(self):
        resp = self.client.post(
            "/api/treasury/fx-transactions/",
            {
                "treasury_account": self.cash.pk,
                "kind": "RECEIPT",
                "currency": self.company.currency_id,
                "amount_fc": "100",
                "transaction_date": self.today,
                "counterpart_account": get_account(self.company, "1990").pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("exchange_rate", resp.data)
