"""fixes11 بند 16 — تزامن الأرصدة الشهرية المخزّنة.

ترحيلان مستقلان متزامنان في الشهر نفسه: قفل (الشركة، الشهر) قبل
إعادة الحساب يسلّلهما، فالرصيد المخزّن النهائي يساوي التجميع
المباشر من سطور القيود الفعّالة ولا يضيع أي قيد.
"""

import datetime
import threading
from decimal import Decimal

from django.db import connection
from django.db.models import Sum
from django.test import TransactionTestCase

from accounting.models import AccountPeriodBalance
from accounting.services import effective_journal_lines, get_account, post_journal
from accounting.tests import make_company


class StoredBalanceConcurrencyTests(TransactionTestCase):
    serialized_rollback = True

    def test_concurrent_postings_same_month_stored_equals_direct(self):
        company, _user = make_company()
        cash = get_account(company, "1000")
        revenue = get_account(company, "4000")
        entry_date = datetime.date(2026, 3, 10)
        amounts = [Decimal("300"), Decimal("700")]
        barrier = threading.Barrier(len(amounts))
        results = []

        def worker(amount):
            try:
                barrier.wait(timeout=30)
                entry = post_journal(
                    company=company,
                    entry_date=entry_date,
                    description=f"قيد متزامن {amount}",
                    lines=[
                        {"account": cash, "debit": amount, "credit": Decimal("0")},
                        {"account": revenue, "debit": Decimal("0"), "credit": amount},
                    ],
                    confirm_negative_treasury=True,
                )
                results.append(("ok", entry.pk))
            except Exception as exc:  # noqa: BLE001 - نتيجة الاختبار
                results.append(("err", str(exc)))
            finally:
                connection.close()

        threads = [threading.Thread(target=worker, args=(amount,)) for amount in amounts]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)

        self.assertEqual(sorted(r[0] for r in results), ["ok", "ok"], results)

        # التجميع المباشر من سطور القيود الفعّالة لشهر مارس.
        direct = (
            effective_journal_lines(company)
            .filter(
                account=cash,
                entry__entry_date__gte=datetime.date(2026, 3, 1),
                entry__entry_date__lte=datetime.date(2026, 3, 31),
            )
            .aggregate(debit=Sum("debit"), credit=Sum("credit"))
        )
        self.assertEqual(direct["debit"], Decimal("1000"))
        self.assertEqual(direct["credit"] or Decimal("0"), Decimal("0"))

        row = AccountPeriodBalance.objects.get(company=company, account=cash, year=2026, month=3)
        self.assertEqual(row.debit, direct["debit"])
        self.assertEqual(row.credit, direct["credit"] or Decimal("0"))
        self.assertEqual(row.opening, Decimal("0"))
        self.assertEqual(row.closing, Decimal("1000"))

        rev = AccountPeriodBalance.objects.get(company=company, account=revenue, year=2026, month=3)
        self.assertEqual(rev.credit, Decimal("1000"))
        self.assertEqual(rev.closing, Decimal("-1000"))
