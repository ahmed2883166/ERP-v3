"""TAX-03 / TAX-04 / N-01: تحديث أرقام الإقرار عند التقديم، وقفل
صف الإقرار قبل التسوية لمنع قيدي تسوية متزامنين."""

import calendar
import threading
from decimal import Decimal

from django.db import connection
from django.test import TestCase, TransactionTestCase

from accounting.models import JournalEntry
from alerts.models import TaxFilingRecord
from tax.models import VatReturn
from tax.services import create_vat_return, settle_vat_return, submit_vat_return
from tax.tests import VatReturnTests
from treasury.models import TreasuryAccount


class VatSubmitRefreshTests(TestCase):
    def setUp(self):
        VatReturnTests.setUp(self)
        self.start = self.today.replace(day=1)
        self.end = self.today.replace(day=calendar.monthrange(self.today.year, self.today.month)[1])

    _post_purchase = VatReturnTests._post_purchase

    def test_submit_recomputes_figures_including_late_invoice(self):
        # TAX-03: مسودة بأرقام صفر، ثم فاتورة مرحّلة متأخرة، ثم
        # تقديم بلا تحديث يدوي — الأرقام المقدمة تشمل المتأخرة،
        # والتسوية اليدوية محفوظة.
        vat = create_vat_return(self.company, self.start, self.end, user=self.user)
        self.assertEqual(vat.input_tax, Decimal("0.00"))
        self.assertEqual(vat.net_payable, Decimal("0.00"))
        VatReturn.objects.filter(pk=vat.pk).update(adjustment=Decimal("10"), adjustment_reason="فروق")
        self._post_purchase()  # ضريبة مدخلات 140 بعد إنشاء المسودة
        submit_vat_return(vat, user=self.user)
        vat.refresh_from_db()
        self.assertEqual(vat.status, VatReturn.Status.SUBMITTED)
        self.assertEqual(vat.input_tax, Decimal("140.00"))
        self.assertEqual(vat.output_tax, Decimal("0.00"))
        self.assertEqual(vat.net_payable, Decimal("-130.00"))  # 0 - 140 + 10

    def test_submit_with_existing_filing_record_completes(self):
        # سجل تقديم موجود لنفس الفترة (فلا تظهر في قائمة المستحق):
        # التقديم يكتمل ويربط السجل القائم بدل خطأ قيد الوحدة.
        import datetime

        existing = TaxFilingRecord.objects.create(
            company=self.company,
            period_key=self.start.strftime("%Y-%m"),
            period_start=self.start,
            period_end=self.end,
            due_date=self.end + datetime.timedelta(days=15),
            filed_by=self.user,
            notes="مسجل من التقويم",
        )
        vat = create_vat_return(self.company, self.start, self.end, user=self.user)
        submit_vat_return(vat, user=self.user)
        vat.refresh_from_db()
        self.assertEqual(vat.status, VatReturn.Status.SUBMITTED)
        self.assertEqual(vat.filed_record_id, existing.pk)
        self.assertEqual(
            TaxFilingRecord.objects.filter(company=self.company, period_key=existing.period_key).count(), 1
        )


class VatSettleConcurrencyTests(TransactionTestCase):
    serialized_rollback = True

    def setUp(self):
        VatReturnTests.setUp(self)
        self.start = self.today.replace(day=1)
        self.end = self.today.replace(day=calendar.monthrange(self.today.year, self.today.month)[1])

    _post_purchase = VatReturnTests._post_purchase

    def test_concurrent_settle_creates_one_journal_only(self):
        # TAX-04 / N-01: تسويتان متزامنتان لنفس الإقرار — قيد واحد،
        # وحركة خزينة واحدة، والثانية مرفوضة.
        self._post_purchase()
        vat = create_vat_return(self.company, self.start, self.end, user=self.user)
        submit_vat_return(vat, user=self.user)
        self.assertEqual(vat.net_payable, Decimal("-140.00"))
        balance_before = TreasuryAccount.objects.get(pk=self.cash.pk).current_balance
        barrier = threading.Barrier(2)
        results = []

        def worker():
            try:
                instance = VatReturn.objects.get(pk=vat.pk)
                account = TreasuryAccount.objects.get(pk=self.cash.pk)
                barrier.wait(timeout=30)
                settle_vat_return(
                    instance,
                    treasury_account=account,
                    settlement_date=self.end,
                    user=self.user,
                    allow_credit_refund=True,
                )
                results.append(("ok", instance.settlement_entry_id))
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
        self.assertIn("سُوّي بالفعل", next(msg for kind, msg in results if kind == "err"))
        entries = JournalEntry.objects.filter(source_type="vat_settlement", source_id=str(vat.pk))
        self.assertEqual(entries.count(), 1)
        vat.refresh_from_db()
        self.assertEqual(vat.settlement_entry_id, entries.get().pk)
        balance_after = TreasuryAccount.objects.get(pk=self.cash.pk).current_balance
        # استرداد 140 مرة واحدة فقط لا مرتين.
        self.assertEqual(balance_after - balance_before, Decimal("140.00"))
