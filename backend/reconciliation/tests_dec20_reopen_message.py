"""بند ٥٧ — رسالة إعادة فتح مطابقة قديمة تسمّي الأحدث المطلوب فتحه أولًا.

الرفض كان صحيحًا (فتح قديمة وفيها أحدث يسيب فترتين مفتوحتين على نفس
الحساب)، لكن رسالته كانت «توجد مطابقة أحدث لنفس الحساب» بلا تسمية، فيدوّر
المستخدم على الشهور بنفسه. والترتيب مقصود: الأحدث أولًا ثم الأقدم.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from modules.tests import make_company
from reconciliation.models import BankReconciliation
from reconciliation.services import reopen_reconciliation
from treasury.models import TreasuryAccount


class ReopenMessageTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            name="بنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            opening_balance=Decimal("0"),
        )

    def _completed(self, year, month):
        return BankReconciliation.objects.create(
            company=self.company,
            treasury_account=self.bank,
            year=year,
            month=month,
            statement_balance=Decimal("0"),
            status=BankReconciliation.Status.COMPLETED,
            completed_at=datetime.datetime(year, month, 28, tzinfo=datetime.timezone.utc),
        )

    def test_refusal_names_the_newer_reconciliations_newest_first(self):
        jan = self._completed(2026, 1)
        self._completed(2026, 2)
        self._completed(2026, 3)
        with self.assertRaises(ValueError) as ctx:
            reopen_reconciliation(jan, user=self.user)
        message = str(ctx.exception)
        self.assertIn("2026/03", message)
        self.assertIn("2026/02", message)
        # الأحدث أولًا: 03 قبل 02 في الرسالة.
        self.assertLess(message.index("2026/03"), message.index("2026/02"))

    def test_reopen_without_newer_reconciliation_still_works(self):
        latest = self._completed(2026, 5)
        reopened = reopen_reconciliation(latest, user=self.user)
        self.assertEqual(reopened.status, BankReconciliation.Status.DRAFT)
