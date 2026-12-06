"""إقرارا ضريبة متزامنان لنفس الفترة — واحد فقط يُنشأ."""

import calendar
import threading

from django.db import connection
from django.test import TransactionTestCase

from tax.models import VatReturn
from tax.services import create_vat_return
from tax.tests import VatReturnTests


class VatReturnDuplicateConcurrencyTests(TransactionTestCase):
    serialized_rollback = True

    def setUp(self):
        VatReturnTests.setUp(self)

    def test_concurrent_create_same_period_only_one_created(self):
        start = self.today.replace(day=1)
        end = self.today.replace(day=calendar.monthrange(self.today.year, self.today.month)[1])
        results = []

        def worker():
            try:
                obj = create_vat_return(self.company, start, end, user=self.user)
                results.append(("ok", obj.pk))
            except Exception as exc:  # noqa: BLE001 - نتيجة الاختبار
                results.append(("err", str(exc)))
            finally:
                connection.close()

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
        self.assertEqual(sorted(kind for kind, _ in results), ["err", "ok"], results)
        self.assertEqual(VatReturn.objects.filter(company=self.company, period_key=start.strftime("%Y-%m")).count(), 1)
        self.assertIn("يوجد إقرار بالفعل", next(msg for kind, msg in results if kind == "err"))
