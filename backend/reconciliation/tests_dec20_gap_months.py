"""TRE-6 — قيود الأشهر التي فاتت بلا مطابقة تظهر بندًا معلّقًا.

بعد آخر مطابقة مكتملة، قيود الشهور التالية غير المطابَقَة كانت تختفي:
ليست في بنود تلك المطابقة (وقعت بعدها) ولا في قيود الفترة الجديدة (وقعت
قبلها)، فيبقى أثرها في الرصيد الدفتري وحده ويستحيل إقفال الفرق.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, post_journal
from modules.tests import make_company
from treasury.models import TreasuryAccount

from .services import book_items, complete_reconciliation, create_reconciliation


class GapMonthsOutstandingTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.bank = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="بنك الفجوة",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
        )

    def _recon(self, year, month, balance="0"):
        return create_reconciliation(
            company=self.company,
            treasury_account=self.bank,
            year=year,
            month=month,
            statement_balance=Decimal(balance),
            created_by=self.user,
        )

    def _manual_entry(self, day, amount="500"):
        return post_journal(
            company=self.company,
            entry_date=day,
            description="تحويل داخلي يدوي",
            lines=[
                {"account": self.bank.account, "debit": Decimal(amount), "credit": Decimal("0")},
                {"account": get_account(self.company, "3100"), "debit": Decimal("0"), "credit": Decimal(amount)},
            ],
            created_by=self.user,
        )

    def test_entry_in_unreconciled_month_appears_in_later_period(self):
        january = self._recon(2026, 1)
        complete_reconciliation(january, user=self.user)
        february_entry = self._manual_entry(datetime.date(2026, 2, 10))
        march = self._recon(2026, 3)
        items = book_items(self.company, self.bank, march.period_start, march.period_end)
        carried = [i for i in items if i["entry_id"] == february_entry.pk]
        self.assertEqual(len(carried), 1)
        self.assertTrue(carried[0]["carried"])
        self.assertEqual(carried[0]["amount"], Decimal("500.00"))

    def test_entry_inside_period_is_not_duplicated(self):
        january = self._recon(2026, 1)
        complete_reconciliation(january, user=self.user)
        march = self._recon(2026, 3)
        inside = self._manual_entry(datetime.date(2026, 3, 5))
        items = book_items(self.company, self.bank, march.period_start, march.period_end)
        matching = [i for i in items if i["entry_id"] == inside.pk]
        self.assertEqual(len(matching), 1)
        self.assertFalse(matching[0]["carried"])
