"""مراجعة 16/12 — القسم ١ بند ٩ (الجزء الباقي): إعادة تقييم لاحقة تدخل رصيد تاريخ أسبق لها.

سيناريو التقرير: حساب دولار، قبض 100$ بسعر 50 في 10 يناير، المتاح كما في
15 يناير = 5,000. بعد إعادة تقييم 31 يناير (+500، والرصيد الحالي 5,500)
صار المتاح كما في 15 يناير نفسه 5,500 — قيد لم يكن له وجود في ذلك التاريخ.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from core.services import get_or_create_currency
from currency.models import ExchangeRate
from retail.tests import make_company

from .models import TreasuryAccount
from .services import (
    available_balance_as_of,
    create_treasury_fx,
    post_treasury_fx,
    post_unrealized_fx,
)

JAN_10 = datetime.date(2026, 1, 10)
JAN_15 = datetime.date(2026, 1, 15)
JAN_31 = datetime.date(2026, 1, 31)
FEB_01 = datetime.date(2026, 2, 1)


class AsOfBalanceFxRevaluationTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        self.usd_account = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك دولار",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            currency=self.usd,
            opening_balance=Decimal("0"),
            current_balance=Decimal("0"),
        )
        doc = create_treasury_fx(
            company=self.company,
            treasury_account=self.usd_account,
            kind="RECEIPT",
            currency=self.usd,
            amount_fc=Decimal("100"),
            exchange_rate=Decimal("50"),
            transaction_date=JAN_10,
            description="تحصيل",
            counterpart_account=get_account(self.company, "1100"),
            created_by=self.user,
        )
        post_treasury_fx(doc, created_by=self.user)
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=JAN_31, rate=Decimal("55"))

    def test_later_revaluation_does_not_leak_into_an_earlier_as_of_balance(self):
        self.assertEqual(available_balance_as_of(self.usd_account, JAN_15), Decimal("5000.00"))

        post_unrealized_fx(self.company, JAN_31, user=self.user)

        self.usd_account.refresh_from_db()
        self.assertEqual(self.usd_account.current_balance, Decimal("5500.00"))
        # 15 يناير لا يتأثر بقيد 31 يناير.
        self.assertEqual(available_balance_as_of(self.usd_account, JAN_15), Decimal("5000.00"))
        # ومن 1 فبراير يظهر أثر التقييم.
        self.assertEqual(available_balance_as_of(self.usd_account, FEB_01), Decimal("5500.00"))

    def test_reversed_revaluation_stays_counted_until_its_reversal_date(self):
        from accounting.services import reverse_journal

        post_unrealized_fx(self.company, JAN_31, user=self.user)
        entry = self.company.journal_entries.filter(source_type="fx_revaluation").order_by("-id").first()
        reverse_journal(entry, created_by=self.user, confirm_negative_treasury=True)

        # القيد عُكس بتاريخ اليوم، فكان فعّالًا في 1 فبراير: رصيد ذلك اليوم
        # يظل 5,500، والمتاح الآن (بعد العكس) 5,000.
        self.assertEqual(available_balance_as_of(self.usd_account, FEB_01), Decimal("5500.00"))
        self.usd_account.refresh_from_db()
        self.assertEqual(self.usd_account.current_balance, Decimal("5000.00"))
        self.assertEqual(available_balance_as_of(self.usd_account), Decimal("5000.00"))
