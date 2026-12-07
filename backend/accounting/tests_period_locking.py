"""fixes14 N-02/N-03/N-07 — تداخل الفترات وقفل الترحيل مع الإقفال.

- N-02: لا سنوات/فترات متداخلة، والترحيل مرفوض إن كانت أي فترة
  منطبقة على التاريخ (أو سنتها) مقفلة ولو وُجدت أخرى مفتوحة.
- N-03/N-07: الترحيل يقفل السنة وفتراتها المنطبقة، والإقفال يقفل
  فترات السنة قبل حساب الأرصدة — فلا قيد يتسلل أثناء الإقفال.
"""

import datetime
import threading
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.test import TestCase, TransactionTestCase
from rest_framework.test import APIClient

from accounting.closing import close_fiscal_year
from accounting.models import JournalEntry
from accounting.services import post_journal
from accounting.tests import make_company
from accounting.tests_closing import _pl_journal
from core.models import FiscalYear, Period
from core.services import create_fiscal_year

JUNE = datetime.date(2024, 6, 15)


def _revenue_journal(company, amount="500"):
    return post_journal(
        company=company,
        entry_date=JUNE,
        description="إيراد متزامن",
        lines=[
            {"account": "1000", "debit": Decimal(amount)},
            {"account": "4000", "credit": Decimal(amount)},
        ],
    )


class PeriodOverlapTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.fy24 = create_fiscal_year(self.company, 2024)

    def test_overlapping_fiscal_year_rejected(self):
        overlapping = FiscalYear(
            company=self.company,
            name="2024-مكررة",
            start_date=datetime.date(2024, 7, 1),
            end_date=datetime.date(2025, 6, 30),
        )
        with self.assertRaises(ValidationError):
            overlapping.clean()

    def test_overlapping_fiscal_year_rejected_via_api(self):
        client = APIClient()
        client.force_authenticate(user=self.user)
        resp = client.post(
            f"/api/core/fiscal-years/?company={self.company.pk}",
            {"name": "متداخلة", "start_date": "2024-07-01", "end_date": "2025-06-30"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(FiscalYear.objects.filter(company=self.company, name="متداخلة").exists())

    def test_overlapping_period_rejected(self):
        overlapping = Period(
            fiscal_year=self.fy24,
            name="يونيو مكررة",
            start_date=datetime.date(2024, 6, 1),
            end_date=datetime.date(2024, 6, 30),
        )
        with self.assertRaises(ValidationError):
            overlapping.clean()

    def test_posting_refused_if_any_applicable_period_closed(self):
        # تداخل قديم عبر ORM (بلا clean): فترة يونيو المفتوحة أقدم،
        # والمقفلة منطبقة على التاريخ نفسه — الترحيل مرفوض.
        Period.objects.create(
            fiscal_year=self.fy24,
            name="يونيو مقفلة متداخلة",
            start_date=datetime.date(2024, 6, 1),
            end_date=datetime.date(2024, 6, 30),
            is_closed=True,
        )
        with self.assertRaises(ValueError) as ctx:
            _revenue_journal(self.company)
        self.assertIn("مقفلة", str(ctx.exception))
        self.assertFalse(JournalEntry.objects.filter(company=self.company, entry_date=JUNE).exists())


class PostingVsClosingConcurrencyTests(TransactionTestCase):
    serialized_rollback = True

    def test_posting_waits_for_closing_then_refused(self):
        company, user = make_company()
        fy = create_fiscal_year(company, 2024)
        _pl_journal(company, JUNE, "1000", "")

        results = []
        started = threading.Event()

        def poster():
            started.set()
            try:
                entry = _revenue_journal(company)
                results.append(("ok", entry.pk))
            except Exception as exc:  # noqa: BLE001 - نتيجة الاختبار
                results.append(("err", str(exc)))
            finally:
                connection.close()

        thread = threading.Thread(target=poster)
        # محاكاة إقفال جارٍ: قفل السنة وفتراتها كما يفعل الإقفال،
        # ثم إتمام الإقفال داخل المعاملة نفسها قبل تحرير القفل.
        with transaction.atomic():
            FiscalYear.objects.select_for_update().get(pk=fy.pk)
            list(fy.periods.select_for_update().order_by("pk"))
            thread.start()
            started.wait(timeout=10)
            thread.join(timeout=2)
            self.assertTrue(thread.is_alive(), "الترحيل لم ينتظر قفل الإقفال")
            _fy, closing_entry = close_fiscal_year(company, fy, user=user)
        thread.join(timeout=60)

        self.assertFalse(thread.is_alive())
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0][0], "err", results)
        self.assertIn("مقفلة", results[0][1])
        # قيد الإقفال أغلق الإيراد الأصلي فقط (1000) — المتزامن لم يدخل.
        closing_debit = sum((line.debit for line in closing_entry.lines.all()), Decimal("0"))
        self.assertEqual(closing_debit, Decimal("1000"))
        fy.refresh_from_db()
        self.assertTrue(fy.is_closed)
