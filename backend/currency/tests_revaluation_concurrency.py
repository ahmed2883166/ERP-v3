"""FX-02: إعادة تقييم متزامنة للعملة نفسها لا ترحّل الفرق مرتين.

بنك فيه 100 USD بسعر 40 (دفتري 4,000)، والسعر يرتفع إلى 50:
الفرق 1,000. خيطان يعيدان التقييم في اللحظة نفسها — قفل
(الشركة، العملة) يسلّسلهما، فيرحّل الأول 1,000 ويرى الثاني
الفرق صفرًا فلا قيد. بلا القفل كان الطرفان يرحّلان 1,000 لكلٍّ
منهما فيصير ربح العملة 2,000 والبنك 6,000 بدل 5,000.
"""

import datetime
import threading
from decimal import Decimal

from django.db import connection
from django.db.models import Sum
from django.test import TransactionTestCase, override_settings
from core.clock import today as clock_today

from accounting.models import JournalEntry
from accounting.services import effective_journal_lines, get_account, post_journal
from core.models import Company, Currency
from core.services import get_or_create_currency

from .models import ExchangeRate
from .services import revalue_currency
from .tests import make_company


@override_settings(TEST_TODAY=datetime.date(2026, 6, 30))
class RevaluationConcurrencyTests(TransactionTestCase):
    serialized_rollback = True

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        self.today = clock_today()
        self.tomorrow = self.today + datetime.timedelta(days=1)
        self.bank = get_account(self.company, "1010")
        revenue = get_account(self.company, "4000")
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=self.today, rate=Decimal("40"))
        ExchangeRate.objects.create(
            company=self.company, currency=self.usd, rate_date=self.tomorrow, rate=Decimal("50")
        )
        post_journal(
            company=self.company,
            entry_date=self.today,
            description="إيداع دولاري",
            currency=self.usd,
            lines=[
                {"account": self.bank, "debit_fc": Decimal("100"), "credit_fc": Decimal("0")},
                {"account": revenue, "debit_fc": Decimal("0"), "credit_fc": Decimal("100")},
            ],
        )

    def test_concurrent_revaluations_post_difference_once(self):
        barrier = threading.Barrier(2)
        results = []
        errors = []

        def worker():
            try:
                barrier.wait(timeout=30)
                company = Company.objects.get(pk=self.company.pk)
                currency = Currency.objects.get(pk=self.usd.pk)
                entry, preview = revalue_currency(company, currency, self.tomorrow)
                results.append((entry.pk if entry else None, preview["total_difference"]))
            except Exception as exc:  # noqa: BLE001 - تُفحص في الأسفل
                errors.append(exc)
            finally:
                connection.close()

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)

        self.assertEqual(errors, [])
        # واحد رحّل الفرق 1,000، والثاني رأى صفرًا فلم يرحّل.
        self.assertEqual(sorted(diff for _, diff in results), ["0.00", "1000.00"])
        self.assertEqual(sum(1 for pk, _ in results if pk is not None), 1)
        entries = JournalEntry.objects.filter(
            company=self.company, source_type="fx_revaluation", status=JournalEntry.Status.POSTED
        )
        self.assertEqual(entries.count(), 1)
        row = (
            effective_journal_lines(self.company)
            .filter(account=self.bank)
            .aggregate(debit=Sum("debit"), credit=Sum("credit"))
        )
        bank_base = (row["debit"] or Decimal("0")) - (row["credit"] or Decimal("0"))
        # 100$ × 50 = 5,000 بالضبط — لا 6,000.
        self.assertEqual(bank_base, Decimal("5000.00"))


@override_settings(TEST_TODAY=datetime.date(2026, 6, 30))
class InvoiceRevaluationConcurrencyTests(TransactionTestCase):
    """فاتورة بيع متبقيها 50$، السعر 40 ← 50: الفرق 500 مرة واحدة."""

    serialized_rollback = True

    def setUp(self):
        from partners.services import create_customer_with_opening
        from retail.models import CustomerReceipt, SalesInvoice
        from treasury.models import TreasuryAccount

        self.company, self.branch, self.user = make_company()
        self.usd = get_or_create_currency("USD")
        self.today = clock_today()
        self.tomorrow = self.today + datetime.timedelta(days=1)
        customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        cash = TreasuryAccount.objects.create(
            company=self.company,
            name="صندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=self.today, rate=Decimal("40"))
        ExchangeRate.objects.create(
            company=self.company, currency=self.usd, rate_date=self.tomorrow, rate=Decimal("50")
        )
        self.sales = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            number="S-USD-1",
            invoice_date=self.today,
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            status=SalesInvoice.Status.POSTED,
            total=Decimal("4000"),
            currency=self.usd,
            exchange_rate=Decimal("40"),
            total_fc=Decimal("100"),
        )
        CustomerReceipt.objects.create(
            company=self.company,
            branch=self.branch,
            customer=customer,
            treasury_account=cash,
            number="R-1",
            receipt_date=self.today,
            amount=Decimal("2000"),
        )

    def test_concurrent_invoice_revaluations_and_rerun_post_once(self):
        from accounting.models import JournalEntry

        from .models import FxInvoiceRevaluation
        from .services import revalue_open_invoices

        barrier = threading.Barrier(2)
        results = []
        errors = []

        def worker():
            try:
                barrier.wait(timeout=30)
                company = Company.objects.get(pk=self.company.pk)
                currency = Currency.objects.get(pk=self.usd.pk)
                rows, _ = revalue_open_invoices(company, currency, self.tomorrow)
                results.append([str(r.difference) for r in rows])
            except Exception as exc:  # noqa: BLE001 - تُفحص في الأسفل
                errors.append(exc)
            finally:
                connection.close()

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)

        self.assertEqual(errors, [])
        # تشغيل رحّل 500، والآخر لم يرحّل شيئًا.
        self.assertEqual(sorted(results), [[], ["500.00"]])
        self.assertEqual(FxInvoiceRevaluation.objects.count(), 1)
        self.assertEqual(
            JournalEntry.objects.filter(company=self.company, source_type="fx_invoice_revaluation").count(),
            1,
        )
        row = (
            effective_journal_lines(self.company)
            .filter(account__code="1100")
            .aggregate(debit=Sum("debit"), credit=Sum("credit"))
        )
        self.assertEqual((row["debit"] or Decimal("0")) - (row["credit"] or Decimal("0")), Decimal("500.00"))

        # إعادة التشغيل بعد الاكتمال بالتاريخ نفسه: لا صف ولا قيد ثانٍ.
        rows, preview = revalue_open_invoices(self.company, self.usd, self.tomorrow, user=self.user)
        self.assertEqual(rows, [])
        self.assertEqual(preview["invoices_with_difference"], 0)
        self.assertEqual(FxInvoiceRevaluation.objects.count(), 1)

    def test_unique_posted_row_per_invoice_and_date(self):
        from django.db import IntegrityError, transaction

        from .models import FxInvoiceRevaluation
        from .services import revalue_open_invoices

        rows, _ = revalue_open_invoices(self.company, self.usd, self.tomorrow, user=self.user)
        self.assertEqual(len(rows), 1)
        first = rows[0]
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                FxInvoiceRevaluation.objects.create(
                    company=self.company,
                    currency=self.usd,
                    invoice_kind="SALES",
                    sales_invoice=self.sales,
                    as_of_date=self.tomorrow,
                    rate=Decimal("50"),
                    remaining_fc=Decimal("50"),
                    carrying_base_before=Decimal("2000"),
                    target_base=Decimal("2500"),
                    difference=Decimal("500"),
                    cumulative_difference=Decimal("500"),
                )
        self.assertEqual(FxInvoiceRevaluation.objects.count(), 1)
        self.assertEqual(first.difference, Decimal("500.00"))
