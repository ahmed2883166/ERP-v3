"""مراجعة 14/12/2026 — الدفعة 8: الخزينة (فروق العملة، الافتتاحي، العكس).

1) إعادة تقييم العملة غير المحققة تُرحّل قيدًا على حساب الخزينة في
   الدليل ولا تُحدّث TreasuryAccount.current_balance، فتبقى شاشة
   المطابقة تُظهر فرقًا دائمًا. الإصلاح: تحديث الرصيد بنفس الفرق في
   المعاملة نفسها، وردّه عند عكس القيد.
5) ترحيل فروق العملة غير المحققة كان قابلًا للتكرار في سباق: الحارس
   قراءة فقط بلا قيد قاعدة بيانات، فنداءان متزامنان يمرّان معًا.
9) القيد الافتتاحي للخزينة يتجاهل حالة القيد (REVERSED) وعكسه لا
   يزامن الرصيد التشغيلي.
10) reverse_treasury_transaction بلا معاملة ذرية: فشل لاحق في نفس
    الخدمة يترك قيد العكس والرصيد مطبَّقين.
"""

import datetime
import threading
from decimal import Decimal
from unittest import mock

from django.db import connection
from django.test import TestCase, TransactionTestCase

from accounting.models import JournalEntry
from accounting.services import get_account, reverse_journal
from core.models import Currency
from currency.models import ExchangeRate
from retail.tests import make_company

from .models import TreasuryAccount
from .services import (
    create_treasury_fx,
    post_treasury_fx,
    post_treasury_opening,
    post_treasury_transaction,
    post_unrealized_fx,
    reverse_treasury_transaction,
    treasury_reconciliation,
)


def _fx_account(company, branch):
    usd, _ = Currency.objects.get_or_create(code="USD", defaults={"name_ar": "دولار"})
    return TreasuryAccount.objects.create(
        company=company,
        branch=branch,
        name="بنك دولار",
        kind=TreasuryAccount.Kind.BANK,
        account=get_account(company, "1010"),
        currency=usd,
        opening_balance=Decimal("0"),
        current_balance=Decimal("0"),
    )


def _post_usd_receipt(company, account, user, today, amount_fc="100", rate="50"):
    doc = create_treasury_fx(
        company=company,
        treasury_account=account,
        kind="RECEIPT",
        currency=account.currency,
        amount_fc=amount_fc,
        exchange_rate=rate,
        transaction_date=today,
        description="تحصيل دولاري",
        counterpart_account=get_account(company, "1100"),
        created_by=user,
    )
    post_treasury_fx(doc, created_by=user)
    return doc


class UnrealizedFxBalanceSyncTests(TestCase):
    """البند 1: قيد إعادة التقييم يجب أن يحرّك رصيد الخزينة التشغيلي."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.account = _fx_account(self.company, self.branch)
        self.today = datetime.date.today()
        _post_usd_receipt(self.company, self.account, self.user, self.today)
        ExchangeRate.objects.create(
            company=self.company,
            currency=self.account.currency,
            rate_date=self.today,
            rate=Decimal("55"),
        )

    def _differences(self):
        return {row["gl_account_code"]: Decimal(row["difference"]) for row in treasury_reconciliation(self.company)}

    def test_revaluation_keeps_operational_balance_in_sync(self):
        self.assertEqual(self._differences()["1010"], Decimal("0.00"))
        post_unrealized_fx(self.company, self.today, user=self.user)
        self.account.refresh_from_db()
        # 100 × (55 − 50) = 500 فوق 5,000
        self.assertEqual(self.account.current_balance, Decimal("5500.00"))
        self.assertEqual(self._differences()["1010"], Decimal("0.00"))

    def test_reversing_revaluation_restores_operational_balance(self):
        result = post_unrealized_fx(self.company, self.today, user=self.user)
        entry = JournalEntry.objects.get(pk=result["journal_entry_id"])
        reverse_journal(entry, created_by=self.user)
        self.account.refresh_from_db()
        self.assertEqual(self.account.current_balance, Decimal("5000.00"))
        self.assertEqual(self._differences()["1010"], Decimal("0.00"))


class UnrealizedFxRepeatConcurrencyTests(TransactionTestCase):
    """البند 5: قيد واحد لكل تاريخ إقفال حتى تحت ترحيلين متزامنين."""

    serialized_rollback = True

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.account = _fx_account(self.company, self.branch)
        self.today = datetime.date.today()
        _post_usd_receipt(self.company, self.account, self.user, self.today)
        ExchangeRate.objects.create(
            company=self.company,
            currency=self.account.currency,
            rate_date=self.today,
            rate=Decimal("55"),
        )

    def test_concurrent_posting_posts_one_revaluation(self):
        barrier = threading.Barrier(2)
        results = []

        def worker():
            try:
                barrier.wait(timeout=30)
                post_unrealized_fx(self.company, self.today, user=self.user)
                results.append("ok")
            except Exception as exc:  # noqa: BLE001 - نتيجة الاختبار
                results.append(type(exc).__name__)
            finally:
                connection.close()

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)

        self.assertEqual(results.count("ok"), 1, results)
        posted = JournalEntry.objects.filter(
            company=self.company,
            source_type="fx_revaluation",
            status=JournalEntry.Status.POSTED,
            reversal_of__isnull=True,
        )
        self.assertEqual(posted.count(), 1)


class TreasuryOpeningReversalTests(TestCase):
    """البند 9: القيد الافتتاحي يحترم حالة القيد ويُزامن الرصيد عند العكس."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.account = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق الفرع",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            opening_balance=Decimal("1000"),
            current_balance=Decimal("0"),
        )

    def test_reversal_restores_operational_balance(self):
        entry = post_treasury_opening(self.account, user=self.user)
        self.assertIsNotNone(entry)
        self.account.refresh_from_db()
        self.assertEqual(self.account.current_balance, Decimal("1000.00"))

        reverse_journal(entry, created_by=self.user)

        self.account.refresh_from_db()
        self.assertEqual(self.account.current_balance, Decimal("0.00"))
        rows = {row["gl_account_code"]: Decimal(row["difference"]) for row in treasury_reconciliation(self.company)}
        self.assertEqual(rows["1000"], Decimal("0.00"))

    def test_opening_can_be_reposted_after_reversal(self):
        entry = post_treasury_opening(self.account, user=self.user)
        reverse_journal(entry, created_by=self.user)

        again = post_treasury_opening(self.account, user=self.user)

        self.assertIsNotNone(again)
        self.assertNotEqual(again.pk, entry.pk)
        self.account.refresh_from_db()
        self.assertEqual(self.account.current_balance, Decimal("1000.00"))


class ReverseTransactionAtomicityTests(TestCase):
    """البند 10: عكس حركة خزينة في معاملة واحدة — فشل السجل يلغي العكس."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.account = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق الفرع",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            opening_balance=Decimal("0"),
            current_balance=Decimal("0"),
        )
        self.txn = post_treasury_transaction(
            company=self.company,
            treasury_account=self.account,
            kind="RECEIPT",
            amount=Decimal("300"),
            transaction_date=datetime.date.today(),
            description="قبض اختبار",
            counterpart_account=get_account(self.company, "1100"),
            created_by=self.user,
        )

    def test_failure_after_reversal_rolls_back_everything(self):
        with mock.patch("treasury.services.log_action", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                reverse_treasury_transaction(self.txn, created_by=self.user)

        self.txn.journal_entry.refresh_from_db()
        self.assertEqual(self.txn.journal_entry.status, JournalEntry.Status.POSTED)
        self.account.refresh_from_db()
        self.assertEqual(self.account.current_balance, Decimal("300.00"))
        self.assertFalse(
            JournalEntry.objects.filter(
                company=self.company, source_type="treasury_reversal", source_id=str(self.txn.pk)
            ).exists()
        )
