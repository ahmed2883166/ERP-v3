"""صرفان متزامنان على خزينة واحدة لا يتجاوزان الرصيد بلا تأكيد.

رصيد 1,000 وصرفان 700 + 700: بلا قفل صف حساب الخزينة كان كل
صرف يقرأ الرصيد نفسه فيمرّ إجمالي 1,400 دون طلب تأكيد الرصيد
السالب. بالقفل يتسلسل الصرفان، والثاني يقرأ 300 فيُطلب التأكيد.
"""

import datetime
import threading
from decimal import Decimal

from django.db import connection
from django.test import TransactionTestCase

from accounting.services import NegativeTreasuryConfirmationRequired, get_account, post_journal
from retail.tests import make_company

from .models import TreasuryAccount, TreasuryTransaction
from .services import post_treasury_transaction


def run_concurrent(fn, count=2):
    barrier = threading.Barrier(count)
    results = []

    def worker():
        try:
            barrier.wait(timeout=30)
            results.append(("ok", fn()))
        except Exception as exc:  # noqa: BLE001 - نتيجة الاختبار
            results.append(("err", exc))
        finally:
            connection.close()

    threads = [threading.Thread(target=worker) for _ in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    return results


class TreasuryDisbursementLockTests(TransactionTestCase):
    serialized_rollback = True

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
            opening_balance=Decimal("1000"),
            current_balance=Decimal("1000"),
        )
        self.today = datetime.date.today()

    def test_concurrent_payments_total_1400_need_negative_confirmation(self):
        def pay():
            return post_treasury_transaction(
                company=self.company,
                treasury_account=TreasuryAccount.objects.get(pk=self.cash.pk),
                kind=TreasuryTransaction.Kind.PAYMENT,
                amount=Decimal("700"),
                transaction_date=self.today,
                description="صرف",
                created_by=self.user,
                confirm_negative_treasury=False,
            ).pk

        results = run_concurrent(pay)
        oks = [r for r in results if r[0] == "ok"]
        errs = [r[1] for r in results if r[0] == "err"]
        self.assertEqual(len(oks), 1, results)
        self.assertEqual(len(errs), 1, results)
        self.assertIsInstance(errs[0], NegativeTreasuryConfirmationRequired)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("300"))
        self.assertEqual(TreasuryTransaction.objects.filter(treasury_account=self.cash).count(), 1)

    def test_concurrent_manual_journals_crediting_treasury_need_confirmation(self):
        def journal():
            return post_journal(
                company=self.company,
                entry_date=self.today,
                description="صرف يدوي",
                lines=[
                    {"account": get_account(self.company, "6000"), "debit": Decimal("700"), "credit": Decimal("0")},
                    {"account": get_account(self.company, "1000"), "debit": Decimal("0"), "credit": Decimal("700")},
                ],
                created_by=self.user,
                confirm_negative_treasury=False,
            ).pk

        results = run_concurrent(journal)
        oks = [r for r in results if r[0] == "ok"]
        errs = [r[1] for r in results if r[0] == "err"]
        self.assertEqual(len(oks), 1, results)
        self.assertEqual(len(errs), 1, results)
        self.assertIsInstance(errs[0], NegativeTreasuryConfirmationRequired)
