"""اختبارات fixes11a — بند 1: النقدية المتاحة صناديق + بنوك نشطة.

بنك 100,000 + صندوق 20,000 كانت تظهر 20,000 فقط لأن الحساب
كان يقصر على Kind.CASH.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from assets.tests_methods import make_company
from cash_commitments.services import monthly_planning
from core.services import create_fiscal_year
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction


class Fixes11aAvailableCashTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2026)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            branch=self.branch,
        )
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            name="البنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            branch=self.branch,
        )

    def test_available_cash_includes_bank_and_cash(self):
        for account, amount in ((self.cash, "20000"), (self.bank, "100000")):
            post_treasury_transaction(
                company=self.company,
                treasury_account=account,
                kind="RECEIPT",
                amount=Decimal(amount),
                transaction_date=datetime.date(2026, 1, 1),
                description="تمويل",
            )
        # خزينة معطّلة برصيد قديم لا تدخل.
        TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق موقوف",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("7777"),
            is_active=False,
        )
        plan = monthly_planning(self.company, year=2026)
        self.assertEqual(Decimal(plan["cash_available"]), Decimal("120000"))
