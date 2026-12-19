"""L-004: مسارات تحقق في المستحقات/المقدمات لا تخرج 500.

الهدف: كل حمولة غير صحيحة (نص في مكان رقم، تاريخ غير صالح، NaN، مبلغ
بمنازل زائدة، شهر خارج المدى، بند بلا كائن) تخرج 400 برسالة، لا 500.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction

from .models import Accrual, Prepayment


class ValidationNever500Tests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        create_fiscal_year(self.company, 2026)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=self.branch,
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("100000"),
            transaction_date=datetime.date(2026, 1, 2),
            description="تمويل",
        )
        roles = seed_default_roles(self.company)
        self.user = User.objects.create_user(
            username="admin",
            password="pass1234",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.expense = get_account(self.company, "6000")
        self.qs = f"?company={self.company.pk}&branch={self.branch.pk}"

    def _prepayment_payload(self, **overrides):
        payload = {
            "company": self.company.pk,
            "expense_account": self.expense.pk,
            "treasury_account": self.cash.pk,
            "total_amount": "12000",
            "months": 12,
            "start_month": "2026-01-01",
            "record_date": "2026-01-01",
            "description": "إيجار",
        }
        payload.update(overrides)
        return payload

    def test_prepayment_bad_months_is_400(self):
        resp = self.client.post(
            f"/api/accruals/prepayments/{self.qs}", self._prepayment_payload(months="abc"), format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_prepayment_bad_start_month_is_400(self):
        resp = self.client.post(
            f"/api/accruals/prepayments/{self.qs}",
            self._prepayment_payload(start_month="not-a-date"),
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_prepayment_nan_amount_is_400(self):
        resp = self.client.post(
            f"/api/accruals/prepayments/{self.qs}", self._prepayment_payload(total_amount="NaN"), format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_prepayment_three_decimals_is_400(self):
        resp = self.client.post(
            f"/api/accruals/prepayments/{self.qs}", self._prepayment_payload(total_amount="100.123"), format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_prepayment_tax_nan_is_400(self):
        resp = self.client.post(
            f"/api/accruals/prepayments/{self.qs}", self._prepayment_payload(tax_amount="NaN"), format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_amortization_run_bad_month_is_400(self):
        resp = self.client.post(f"/api/accruals/amortization-runs/{self.qs}", {"year": "x", "month": 13}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_terminate_with_bad_date_is_400(self):
        prep = Prepayment.objects.create(
            company=self.company,
            branch=self.branch,
            description="مقدم",
            expense_account=self.expense,
            total_amount=Decimal("1000"),
            months=2,
            start_month=datetime.date(2026, 1, 1),
            record_date=datetime.date(2026, 1, 1),
            treasury_account=self.cash,
        )
        resp = self.client.post(
            f"/api/accruals/prepayments/{prep.pk}/terminate/{self.qs}",
            {"termination_date": "not-a-date"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_accrual_installments_payload_not_objects_is_400(self):
        accrual = Accrual.objects.create(
            company=self.company,
            branch=self.branch,
            description="مستحق",
            expense_account=self.expense,
            amount=Decimal("1000"),
            due_date=datetime.date(2026, 1, 31),
            record_date=datetime.date(2026, 1, 1),
        )
        resp = self.client.post(
            f"/api/accruals/accruals/{accrual.pk}/installments/{self.qs}",
            {"installments": ["نص", 5]},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
