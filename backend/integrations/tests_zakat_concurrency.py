"""BUG-039: اعتماد/سداد زكاة متزامن — قيد استحقاق واحد وقيد سداد واحد."""

import datetime
import threading
from decimal import Decimal

from django.db import connection
from django.test import TransactionTestCase

from accounting.models import JournalEntry
from accounting.services import get_account
from integrations.models import ZakatReturn
from integrations.services import approve_zakat, pay_zakat
from integrations.tests import make_company
from treasury.models import TreasuryAccount


class ZakatConcurrencyTests(TransactionTestCase):
    serialized_rollback = True

    def setUp(self):
        self.company, self.branch, self.user, self.approver = make_company(country="SA", currency="SAR")
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="البنك",
            kind=TreasuryAccount.Kind.BANK,
            account=get_account(self.company, "1010"),
            current_balance=Decimal("100000"),
        )
        # تمويل دفتري لحساب البنك حتى لا يرفض تحذير الخزينة السالبة السداد.
        from accounting.services import post_journal

        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 1, 1),
            description="تمويل",
            lines=[
                {"account": get_account(self.company, "1010"), "debit": Decimal("100000"), "credit": Decimal("0")},
                {"account": get_account(self.company, "3000"), "debit": Decimal("0"), "credit": Decimal("100000")},
            ],
            created_by=self.user,
        )
        self.zakat = ZakatReturn.objects.create(
            company=self.company,
            period_start=datetime.date(2026, 1, 1),
            # فترة منتهية: اعتماد فترة لم تنته بعد مرفوض (مراجعة 16 ديسمبر، بند 7).
            period_end=datetime.date(2026, 11, 30),
            equity=Decimal("1000000"),
            long_term_liabilities=Decimal("200000"),
            provisions=Decimal("50000"),
            fixed_assets=Decimal("300000"),
            long_term_investments=Decimal("100000"),
            created_by=self.user,
        )

    def _run_concurrent(self, fn):
        results = []

        def worker():
            try:
                results.append(("ok", fn()))
            except Exception as exc:  # noqa: BLE001 - نتيجة الاختبار
                results.append(("err", str(exc)))
            finally:
                connection.close()

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
        return results

    def test_concurrent_approve_then_pay_single_journals(self):
        approve_results = self._run_concurrent(
            lambda: approve_zakat(ZakatReturn.objects.get(pk=self.zakat.pk), user=self.approver).pk
        )
        self.assertEqual(sorted(kind for kind, _ in approve_results), ["err", "ok"], approve_results)
        pay_results = self._run_concurrent(
            lambda: (
                pay_zakat(
                    ZakatReturn.objects.get(pk=self.zakat.pk),
                    TreasuryAccount.objects.get(pk=self.cash.pk),
                    user=self.user,
                ).pk
            )
        )
        self.assertEqual(sorted(kind for kind, _ in pay_results), ["err", "ok"], pay_results)
        self.assertEqual(JournalEntry.objects.filter(company=self.company, source_type="zakat_return").count(), 1)
        self.assertEqual(JournalEntry.objects.filter(company=self.company, source_type="zakat_payment").count(), 1)
        self.cash.refresh_from_db()
        # 100,000 − 20,049.44 (الزكاة بالنسبة المحسوبة من أيام الفترة)
        self.assertEqual(self.cash.current_balance, Decimal("79950.56"))
        self.zakat.refresh_from_db()
        self.assertEqual(self.zakat.status, ZakatReturn.Status.PAID)
