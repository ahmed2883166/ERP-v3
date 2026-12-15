"""مراجعة 15/12 — مدخلات غير رقمية في شاشة المطابقة (400 لا 500)."""

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from modules.tests import make_company
from treasury.models import TreasuryAccount


class ReconciliationInputTests(TestCase):
    def setUp(self):
        self.company, self.admin = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.account = TreasuryAccount.objects.create(
            company=self.company,
            name="بنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            branch=self.branch,
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def test_non_numeric_statement_balance_is_400(self):
        response = self.client.post(
            "/api/reconciliation/reconciliations/",
            {
                "treasury_account": self.account.pk,
                "year": 2026,
                "month": 1,
                "statement_balance": "abc",
            },
            format="json",
        )
        self.assertEqual(response.status_code, 400, getattr(response, "data", response.content))
