"""عكس تحصيل خزينة بتاريخ تنفيذ العكس لا تاريخ التحصيل الأصلي."""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from accounting.models import JournalEntry
from accounting.services import get_account, reverse_journal
from core.models import Period
from core.services import create_fiscal_year
from retail.tests import make_company

from .models import TreasuryAccount, TreasuryTransaction
from .services import post_treasury_transaction
from core.dates_ar import fmt_date_ar


class CollectionReversalDateTests(TestCase):
    def test_reversal_uses_actual_date_when_original_period_closed(self):
        company, branch, user = make_company()
        cash = TreasuryAccount.objects.create(
            company=company,
            branch=branch,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(company, "1000"),
        )
        today = timezone.localdate()
        receipt = post_treasury_transaction(
            company=company,
            treasury_account=cash,
            kind="RECEIPT",
            amount=Decimal("5000"),
            transaction_date=today,
            description="تحصيل يناير",
            created_by=user,
        )
        original_date = datetime.date(today.year, 1, 10)
        TreasuryTransaction.objects.filter(pk=receipt.pk).update(transaction_date=original_date)
        JournalEntry.objects.filter(pk=receipt.journal_entry_id).update(entry_date=original_date)
        Period.objects.filter(
            fiscal_year__company=company,
            start_date__lte=original_date,
            end_date__gte=original_date,
        ).update(is_closed=True)

        reversal = reverse_journal(receipt.journal_entry, created_by=user)

        self.assertEqual(reversal.entry_date, today)
        self.assertIn(fmt_date_ar(original_date), reversal.description)
        cash.refresh_from_db()
        self.assertEqual(cash.current_balance, Decimal("0"))


class FutureDatedCollectionReversalTests(TestCase):
    def test_future_dated_receipt_is_refused_and_nothing_to_reverse(self):
        # كان القبض المستقبلي يُرحّل ثم يُرفض عكسه لأنه يسبقه. بقاعدة
        # ١٨ ديسمبر صار القبض نفسه مرفوضًا قبل الترحيل، فلا حركة ولا قيد.
        company, branch, user = make_company()
        cash = TreasuryAccount.objects.create(
            company=company,
            branch=branch,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(company, "1000"),
        )
        future = timezone.localdate() + datetime.timedelta(days=60)
        create_fiscal_year(company, future.year)
        with self.assertRaises(ValueError):
            post_treasury_transaction(
                company=company,
                treasury_account=cash,
                kind="RECEIPT",
                amount=Decimal("5000"),
                transaction_date=future,
                description="تحصيل مستقبلي",
                created_by=user,
            )
        cash.refresh_from_db()
        self.assertEqual(cash.current_balance, Decimal("0"))
        self.assertFalse(TreasuryTransaction.objects.filter(treasury_account=cash, transaction_date=future).exists())
