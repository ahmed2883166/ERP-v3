"""L-031: المسار المحمَّل مسبقًا يعطي نفس رقم المسار الفردي.

التحميل المسبق (شاشة الخزائن) صار يجمع تحويلات الشركة مرة واحدة بدل
استعلام لكل صف. الإثبات: خزينة عليها تحويل مستقبلي وآخر معكوس تُعطي
نفس «المتاح حتى اليوم» في المسارين.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from core.models import Branch
from core.services import create_fiscal_year
from retail.tests import make_company

from .models import TreasuryAccount
from .services import (
    _treasury_balance_prefetch,
    available_balance_as_of,
    post_treasury_transaction,
    post_treasury_transfer,
    reverse_treasury_transfer,
)

TODAY = datetime.date.today()


class AvailableBalancePrefetchTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        create_fiscal_year(self.company, TODAY.year)
        self.branch_b = Branch.objects.create(company=self.company, name="فرع ب")
        self.cash_a = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق أ",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        self.cash_b = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch_b,
            name="صندوق ب",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1010"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash_a,
            kind="RECEIPT",
            amount=Decimal("10000"),
            transaction_date=TODAY - datetime.timedelta(days=10),
            description="تمويل",
        )

    def test_prefetched_matches_single_path(self):
        # تحويل مستقبلي وآخر معكوس في الماضي.
        post_treasury_transfer(
            company=self.company,
            from_account=self.cash_a,
            to_account=self.cash_b,
            amount=Decimal("1500"),
            transfer_date=TODAY + datetime.timedelta(days=5),
            created_by=self.admin,
        )
        reversed_transfer = post_treasury_transfer(
            company=self.company,
            from_account=self.cash_a,
            to_account=self.cash_b,
            amount=Decimal("700"),
            transfer_date=TODAY - datetime.timedelta(days=3),
            created_by=self.admin,
        )
        reverse_treasury_transfer(reversed_transfer, created_by=self.admin)

        prefetched = _treasury_balance_prefetch(self.company)
        for account in (self.cash_a, self.cash_b):
            single = available_balance_as_of(account)
            loaded = available_balance_as_of(account, prefetched=prefetched)
            self.assertEqual(loaded, single, f"اختلاف في {account.name}")
        # قيم صريحة: صندوق أ = 10,000 تمويل، والتحويل المستقبلي 1,500 لا
        # يُخصم من متاح اليوم، والتحويل 700 عُكس فلا أثر له.
        self.assertEqual(available_balance_as_of(self.cash_a, prefetched=prefetched), Decimal("10000"))
        self.assertEqual(available_balance_as_of(self.cash_b, prefetched=prefetched), Decimal("0"))
        # قبل العكس (أمس): التحويل 700 كان فعّالًا ⇒ 10,000 − 700 = 9,300.
        yesterday = TODAY - datetime.timedelta(days=1)
        self.assertEqual(
            available_balance_as_of(self.cash_a, yesterday, prefetched=prefetched), Decimal("9300")
        )
        self.assertEqual(available_balance_as_of(self.cash_a, yesterday), Decimal("9300"))
