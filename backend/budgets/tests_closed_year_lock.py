"""حارس السنة المالية المقفلة على الموازنات + تسلسل حفظ الشبكة المتزامن.

ملاحظتان مؤكدتان في مراجعة موديول الموازنات (ديسمبر 2026):

1) سنة مقفلة كانت تقبل تعديل موازنتها: `save_grid` لا يفحص
   `fiscal_year.is_closed`، وسطور الموازنة القياسية (POST/PATCH/DELETE)
   لا تفحصه أيضًا. سنة أُغلق قيدها واعتُمدت أرقامها لا يجوز أن تتغير
   رقابتها بعد ذلك؛ الطريق الوحيد إعادة فتحها أولًا.

2) حفظان متزامنان لنفس السنة: `update_or_create` على
   unique_together (company, fiscal_year, account, month) بلا قفل،
   وبترتيب صفوف مختلف بين الحفظين يقفل كل منهما صفوفًا يحتاجها الآخر
   فيقتل PostgreSQL أحدهما بجمود (deadlock) — خطأ 500 للمستخدم.
   الإصلاح: قفل صف السنة المالية قبل الكتابة + ترتيب كتابة ثابت.
"""

import datetime
import threading
import traceback
from decimal import Decimal

from django.db import connections
from django.test import TestCase, TransactionTestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from budgets.models import BudgetLine
from budgets.services import budget_vs_actual
from budgets.tests import make_company
from core.models import FiscalYear
from core.services import build_periods, create_fiscal_year

LINES_URL = "/api/budgets/lines/"
GRID_URL = "/api/budgets/lines/save-grid/"


class BudgetClosedYearGuardTests(TestCase):
    """سنة مقفلة: لا كتابة من الشبكة ولا من السطور القياسية، والقراءة تعمل."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.expense = get_account(self.company, "6000")
        self.open_year = create_fiscal_year(self.company, 2026)
        self.closed_year = FiscalYear.objects.create(
            company=self.company,
            name="2025",
            start_date=datetime.date(2025, 1, 1),
            end_date=datetime.date(2025, 12, 31),
            is_closed=True,
        )
        build_periods(self.closed_year)

    def _grid(self, fiscal_year, lines):
        return self.client.post(GRID_URL, {"fiscal_year": fiscal_year.pk, "lines": lines}, format="json")

    def test_save_grid_rejects_closed_year(self):
        resp = self._grid(self.closed_year, [{"account": "6000", "month": 1, "amount": "1000"}])

        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مقفلة", str(resp.data["detail"]))
        self.assertFalse(BudgetLine.objects.filter(fiscal_year=self.closed_year).exists())

    def test_save_grid_still_saves_open_year(self):
        resp = self._grid(self.open_year, [{"account": "6000", "month": 1, "amount": "1000"}])

        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["saved"], 1)
        self.assertTrue(BudgetLine.objects.filter(fiscal_year=self.open_year, month=1, amount=Decimal("1000")).exists())

    def test_create_line_rejects_closed_year(self):
        resp = self.client.post(
            LINES_URL,
            {"fiscal_year": self.closed_year.pk, "account": self.expense.pk, "month": 1, "amount": "500"},
            format="json",
        )

        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مقفلة", str(resp.data))
        self.assertFalse(BudgetLine.objects.filter(fiscal_year=self.closed_year).exists())

    def test_update_and_delete_reject_closed_year(self):
        line = BudgetLine.objects.create(
            company=self.company,
            fiscal_year=self.open_year,
            account=self.expense,
            month=1,
            amount=Decimal("100"),
        )
        # تُقفل السنة بعد وجود السطر: التعديل والحذف مرفوضان، والسطر كما هو.
        FiscalYear.objects.filter(pk=self.open_year.pk).update(is_closed=True)

        patched = self.client.patch(f"{LINES_URL}{line.pk}/", {"amount": "250"}, format="json")
        deleted = self.client.delete(f"{LINES_URL}{line.pk}/")

        self.assertEqual(patched.status_code, 400, patched.content)
        self.assertIn("مقفلة", str(patched.data))
        self.assertEqual(deleted.status_code, 400, deleted.content)
        line.refresh_from_db()
        self.assertEqual(line.amount, Decimal("100"))

    def test_report_reads_closed_year(self):
        BudgetLine.objects.create(
            company=self.company,
            fiscal_year=self.closed_year,
            account=self.expense,
            month=1,
            amount=Decimal("1000"),
        )

        resp = self.client.get(f"/api/budgets/report/?fiscal_year={self.closed_year.pk}")

        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["totals"]["expense"]["budgeted"], "1000.00")


class BudgetGridConcurrencyTests(TransactionTestCase):
    """حفظان متزامنان لنفس السنة: كلاهما ينجح، ولا 500 من جمود."""

    serialized_rollback = True

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.fy = create_fiscal_year(self.company, 2026)

    def _save_concurrently(self, orders):
        barrier = threading.Barrier(len(orders))
        results = [None] * len(orders)
        errors = [None] * len(orders)

        def worker(index, lines):
            client = APIClient()
            client.force_authenticate(user=self.user)
            try:
                barrier.wait()
                resp = client.post(GRID_URL, {"fiscal_year": self.fy.pk, "lines": lines}, format="json")
                results[index] = (resp.status_code, resp.content[:200])
            except Exception:  # noqa: BLE001 — يُعاد كفشل اختبار مع أثره
                errors[index] = traceback.format_exc()
            finally:
                connections.close_all()

        threads = [threading.Thread(target=worker, args=(i, lines)) for i, lines in enumerate(orders)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        return results, errors

    def test_opposite_row_order_does_not_deadlock(self):
        forward = [{"account": "6000", "month": m, "amount": "100"} for m in range(1, 7)]
        backward = [{"account": "6000", "month": m, "amount": "200"} for m in range(6, 0, -1)]

        results, errors = self._save_concurrently([forward, backward])

        self.assertEqual([e for e in errors if e], [])
        self.assertEqual([r[0] for r in results], [200, 200])
        # الحفظان كُتبا كاملين: ستة أشهر، وكل مبلغ من أحد الحفظين.
        amounts = list(
            BudgetLine.objects.filter(company=self.company, fiscal_year=self.fy).values_list("month", "amount")
        )
        self.assertEqual(sorted(month for month, _ in amounts), [1, 2, 3, 4, 5, 6])
        self.assertTrue(all(amount in (Decimal("100.00"), Decimal("200.00")) for _, amount in amounts))

    def test_same_cell_saved_twice_keeps_one_row(self):
        results, errors = self._save_concurrently(
            [
                [{"account": "6000", "month": 1, "amount": "100"}],
                [{"account": "6000", "month": 1, "amount": "200"}],
            ]
        )

        self.assertEqual([e for e in errors if e], [])
        self.assertEqual([r[0] for r in results], [200, 200])
        rows = BudgetLine.objects.filter(company=self.company, fiscal_year=self.fy, month=1)
        self.assertEqual(rows.count(), 1)
        self.assertIn(rows.get().amount, (Decimal("100.00"), Decimal("200.00")))


class BudgetNonJanuaryFiscalYearTests(TestCase):
    """الشهر في الموازنة ترتيب داخل السنة المالية، لا رقم الشهر الميلادي.

    سنة مالية تبدأ يوليو: الشهر 1 = يوليو، والشهر 4 = أكتوبر. تقرير
    «حتى شهر N» يجب أن يجمع مخطط وفعلي نفس الأشهر — لا أشهرًا ميلادية.
    """

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.fy = FiscalYear.objects.create(
            company=self.company,
            name="2025/2026",
            start_date=datetime.date(2025, 7, 1),
            end_date=datetime.date(2026, 6, 30),
        )
        build_periods(self.fy)
        self.expense = get_account(self.company, "6000")

    def _totals(self, up_to_month):
        report = budget_vs_actual(self.company, self.fy, up_to_month=up_to_month)
        return report, report["totals"]["expense"]

    def test_up_to_month_follows_fiscal_months(self):
        BudgetLine.objects.create(
            company=self.company, fiscal_year=self.fy, account=self.expense, month=1, amount=Decimal("1000")
        )
        BudgetLine.objects.create(
            company=self.company, fiscal_year=self.fy, account=self.expense, month=4, amount=Decimal("4000")
        )

        first, totals_first = self._totals(1)
        fourth, totals_fourth = self._totals(4)
        whole, totals_whole = self._totals(None)

        self.assertEqual(first["date_to"], "2025-07-31")
        self.assertEqual(totals_first["budgeted"], "1000.00")
        self.assertEqual(fourth["date_to"], "2025-10-31")
        self.assertEqual(totals_fourth["budgeted"], "5000.00")
        self.assertEqual(whole["date_to"], "2026-06-30")
        self.assertEqual(totals_whole["budgeted"], "5000.00")
