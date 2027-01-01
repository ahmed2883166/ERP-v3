"""١٨ ديسمبر — لا حركة خزينة مباشرة بتاريخ مستقبلي (الحارس المركزي).

القبض والصرف نقد حقيقي: تسجيلهما بتاريخ لم يأتِ يحرّك الرصيد والدفتر اليوم
لحدث لم يقع. الحارس في `post_treasury_transaction` نفسه، فأي مسار جديد
يمرّ منه مقفول تلقائيًا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, seed_default_chart
from core.clock import today as clock_today
from core.services import create_company_with_setup
from core.test_support import open_rollover_periods
from core.testing import unique_company_name
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction


class NoFutureCashMovementTests(TestCase):
    def setUp(self):
        # شركة بسيطة بلا تفعيل أنشطة: الاختبار على خدمة الخزينة مباشرة.
        self.company = create_company_with_setup(name=unique_company_name())
        # عبور رأس السنة: بيانات ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(self.company)
        seed_default_chart(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = None
        self.today = clock_today()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            current_balance=Decimal("0"),
        )

    def _post(self, day, kind=TreasuryTransaction.Kind.RECEIPT, amount="1000"):
        return post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind=kind,
            amount=Decimal(amount),
            transaction_date=day,
            description="حركة اختبار",
        )

    def test_future_receipt_is_refused_and_balance_unchanged(self):
        with self.assertRaisesMessage(ValueError, "في المستقبل"):
            self._post(self.today + datetime.timedelta(days=1))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("0"))
        self.assertEqual(self.cash.transactions.count(), 0)

    def test_future_payment_is_refused(self):
        self._post(self.today, amount="5000")
        with self.assertRaisesMessage(ValueError, "في المستقبل"):
            self._post(self.today + datetime.timedelta(days=30), kind=TreasuryTransaction.Kind.PAYMENT, amount="100")
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("5000"))

    def test_today_and_past_are_allowed(self):
        self._post(self.today, amount="5000")
        self._post(self.today - datetime.timedelta(days=5), amount="250")
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("5250"))
        self.assertEqual(self.cash.transactions.count(), 2)
