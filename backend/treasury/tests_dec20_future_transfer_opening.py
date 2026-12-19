"""TRE-7: تحويل خزينة وقيد افتتاحي بتاريخ مستقبلي — مرفوض عند الترحيل.

الحركة المستقبلية كانت تُرحَّل فورًا فتُحرّك الرصيد التشغيلي قبل وقوعها.
الفحص في مسار الترحيل نفسه (post_treasury_transaction كان فيه، والتحويل
والافتتاحي لم يمرّا عليه).
"""

import datetime

from django.test import TestCase

from accounting.services import get_account
from core.services import create_fiscal_year
from retail.tests import make_company

from .models import TreasuryAccount
from .services import post_treasury_opening, post_treasury_transfer


class FutureDatedTreasuryTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2026)
        create_fiscal_year(self.company, 2027)
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            opening_balance="5000",
        )
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="البنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
        )

    def test_future_dated_transfer_is_refused(self):
        future = datetime.date.today() + datetime.timedelta(days=10)
        with self.assertRaisesMessage(ValueError, "المستقبل"):
            post_treasury_transfer(
                company=self.company,
                from_account=self.cash,
                to_account=self.bank,
                amount="1000",
                transfer_date=future,
                description="تحويل مستقبلي",
            )

    def test_future_dated_opening_is_refused(self):
        future = datetime.date.today() + datetime.timedelta(days=10)
        with self.assertRaisesMessage(ValueError, "المستقبل"):
            post_treasury_opening(self.cash, user=self.user, entry_date=future)
