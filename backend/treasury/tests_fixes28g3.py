"""fixes28 G3: عكس تحويل يُنزل الخزينة تحت الصفر يطلب تأكيدًا (409)."""

from decimal import Decimal

import datetime

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from retail.tests import make_company

from .models import TreasuryAccount
from .services import post_treasury_transfer


class NegativeTreasuryReversalTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            opening_balance=Decimal("10000"),
            current_balance=Decimal("10000"),
        )
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("5000"),
            current_balance=Decimal("5000"),
        )
        self.today = datetime.date.today()

    def _balances(self):
        self.cash.refresh_from_db()
        self.bank.refresh_from_db()
        return self.cash.current_balance, self.bank.current_balance

    def test_reverse_negative_needs_confirmation_then_confirmed(self):
        first = post_treasury_transfer(
            company=self.company,
            from_account=self.cash,
            to_account=self.bank,
            amount=Decimal("8000"),
            transfer_date=self.today,
            created_by=self.user,
        )
        post_treasury_transfer(
            company=self.company,
            from_account=self.bank,
            to_account=self.cash,
            amount=Decimal("12000"),
            transfer_date=self.today,
            created_by=self.user,
        )
        client = APIClient()
        client.force_authenticate(self.user)
        resp = client.post(f"/api/treasury/transfers/{first.pk}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertEqual(resp.data["code"], "negative_treasury_confirmation_required")
        self.assertEqual(self._balances(), (Decimal("14000"), Decimal("1000")))
        resp = client.post(
            f"/api/treasury/transfers/{first.pk}/reverse/",
            {},
            format="json",
            HTTP_X_CONFIRM_NEGATIVE_TREASURY="true",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "REVERSED")
        self.assertEqual(self._balances(), (Decimal("22000"), Decimal("-7000")))
