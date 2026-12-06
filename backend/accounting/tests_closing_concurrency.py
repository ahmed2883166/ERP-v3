"""fixes9 بند 13 — تزامن إقفال السنة المالية.

إقفالان متزامنان على السنة نفسها: قفل صف السنة يسلّلهما، واحد
ينجح بقيد إقفال واحد والثاني يُرفض نظيفًا.
"""

import datetime
import threading

from django.db import connection
from django.test import TransactionTestCase

from accounting.closing import close_fiscal_year
from accounting.models import JournalEntry
from accounting.tests import make_company
from accounting.tests_closing import _pl_journal
from core.services import create_fiscal_year


def run_concurrent(fn, count=2):
    results = []

    def worker():
        try:
            results.append(("ok", fn()))
        except Exception as exc:  # noqa: BLE001 - نتيجة الاختبار
            results.append(("err", str(exc)))
        finally:
            connection.close()

    threads = [threading.Thread(target=worker) for _ in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    return results


class ClosingConcurrencyTests(TransactionTestCase):
    serialized_rollback = True

    def test_concurrent_closes_create_one_closing_entry(self):
        company, user = make_company()
        fy = create_fiscal_year(company, 2024)
        _pl_journal(company, datetime.date(2024, 6, 15), "1000", "400")

        def close():
            _fy, entry = close_fiscal_year(company, fy, user=user)
            return entry.pk if entry else None

        results = run_concurrent(close)
        oks = [r for r in results if r[0] == "ok"]
        errs = [r for r in results if r[0] == "err"]
        self.assertEqual(len(oks), 1, results)
        self.assertEqual(len(errs), 1, results)
        self.assertIn("مقفلة بالفعل", errs[0][1])
        closing_entries = JournalEntry.objects.filter(company=company, source_type="closing")
        self.assertEqual(closing_entries.count(), 1)
        fy.refresh_from_db()
        self.assertTrue(fy.is_closed)
        self.assertEqual(fy.closing_entry_id, closing_entries.first().pk)
