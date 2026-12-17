"""تقرير فروق العملة التاريخي: حالة المستند النهارده ليست حكمًا على ماضيه.

مستند أُجري في يناير وعُكس في مارس كان فعّالًا في كشف يناير — الفلترة
بحالة المستند الحالية (POSTED) كانت تُسقطه من كل تقرير تاريخي بأثر
رجعي، فتُقرأ فروق عملة لم تكن قائمة، وتخالف رصيد الأستاذ المقروء في
التاريخ نفسه (available_balance_as_of).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry
from accounting.services import get_account, reverse_journal
from core.services import get_or_create_currency
from currency.models import ExchangeRate
from retail.tests import make_company

from .models import TreasuryAccount
from .services import (
    create_treasury_fx,
    post_treasury_fx,
    post_unrealized_fx,
    reverse_treasury_fx,
    unrealized_fx_summary,
)

JAN_10 = datetime.date(2026, 1, 10)
JAN_20 = datetime.date(2026, 1, 20)
JAN_31 = datetime.date(2026, 1, 31)
FEB_05 = datetime.date(2026, 2, 5)
FEB_28 = datetime.date(2026, 2, 28)


class FxHistoryAsOfTests(TestCase):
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
            current_balance=Decimal("0"),
        )
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=JAN_20, rate=Decimal("55"))
        self.doc = self._receipt("100", "50", JAN_10)

    def _receipt(self, fc, rate, day):
        doc = create_treasury_fx(
            company=self.company,
            treasury_account=self.usd_account,
            kind="RECEIPT",
            currency=self.usd,
            amount_fc=Decimal(fc),
            exchange_rate=Decimal(rate),
            transaction_date=day,
            description="تحصيل",
            counterpart_account=get_account(self.company, "1100"),
            created_by=self.user,
        )
        return post_treasury_fx(doc, created_by=self.user)

    def _row(self, as_of):
        summary = unrealized_fx_summary(self.company, as_of)
        return next((r for r in summary["rows"] if r["treasury_account_id"] == self.usd_account.pk), None)

    def test_document_reversed_after_as_of_still_counts_at_as_of(self):
        # العكس بتاريخ اليوم، والتقرير عن ٣١ يناير: المستند كان فعّالًا حينها.
        reverse_treasury_fx(self.doc, created_by=self.user)
        row = self._row(JAN_31)
        self.assertIsNotNone(row, "المستند المعكوس لاحقًا سقط من تقرير تاريخي")
        self.assertEqual(row["fc_balance"], "100.00")
        self.assertEqual(row["book_value"], "5000.00")
        self.assertEqual(row["difference"], "500.00")

    def test_document_reversed_before_as_of_does_not_count(self):
        # نفس العكس، لكن التقرير في تاريخ العكس نفسه: لا أثر للمستند.
        reverse_treasury_fx(self.doc, created_by=self.user)
        today = datetime.date.today()
        self.assertIsNone(self._row(today), "المستند المعكوس ظهر في تقرير بعد تاريخ العكس")

    def test_revaluation_entry_reversed_after_as_of_still_counts_at_as_of(self):
        # قيد إعادة تقييم ٣١ يناير عُكس في ٥ فبراير: كشف ٣١ يناير يظل يرى أثره.
        post_unrealized_fx(self.company, JAN_31, user=self.user)
        entry = JournalEntry.objects.get(company=self.company, source_type="fx_revaluation", entry_date=JAN_31)
        reverse_journal(entry, created_by=self.user, entry_date=FEB_05)

        row = self._row(JAN_31)
        self.assertEqual(row["book_value"], "5500.00")
        self.assertEqual(row["difference"], "0.00")

    def test_revaluation_entry_reversed_before_as_of_does_not_count(self):
        # الكشف بعد تاريخ العكس: أثر القيد سقط، فالفرق غير المحقق عاد 500.
        post_unrealized_fx(self.company, JAN_31, user=self.user)
        entry = JournalEntry.objects.get(company=self.company, source_type="fx_revaluation", entry_date=JAN_31)
        reverse_journal(entry, created_by=self.user, entry_date=FEB_05)

        row = self._row(FEB_28)
        self.assertEqual(row["book_value"], "5000.00")
        self.assertEqual(row["difference"], "500.00")
