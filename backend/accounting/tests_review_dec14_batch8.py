"""مراجعة 14/12/2026 — الدفعة 8: المحاسبة (ترتيب الأقفال، التزامن، حساب معطّل).

2) جمود محتمل (deadlock) بين إعادة فتح السنة وإلغاء قيد: إعادة الفتح
   تقفل السنة والفترات ثم القيد، وreverse_journal تقفل القيد ثم
   السنة في _check_period_open — ترتيب أقفال معكوس.
3) ترحيل متزامن في شهرين مختلفين يترك افتتاح الشهر اللاحق قديمًا:
   آخر شهر يُحسب قبل الأقفال.
4) حارس تجاوز الموازنة سباقي: قيدان متزامنان تحت الموازنة ومجموعهما
   فوقها يمرّان معًا.
6) حساب معطّل يمنع عكس قيده القديم وإقفال سنته.
"""

import datetime
import threading
from decimal import Decimal
from unittest import mock

from django.db import connection
from django.db.models.query import QuerySet
from django.test import TestCase, TransactionTestCase

from budgets.models import BudgetLine
from core.services import create_fiscal_year

from .models import AccountPeriodBalance, JournalEntry
from .services import BudgetOverrunConfirmationRequired, get_account, post_journal, reverse_journal
from .tests import make_company
from .closing import close_fiscal_year


def _drop_period_rows(company, drop_years=True):
    """شركة بلا فترات محاسبية: _check_period_open لا يقفل صفوف سنة/فترة،
    فتبقى مسابقة الترحيل المتزامن ممكنة كما في شركة لم تُنشئ فترات بعد."""
    from core.models import FiscalYear, Period

    Period.objects.filter(fiscal_year__company=company).delete()
    if drop_years:
        FiscalYear.objects.filter(company=company).delete()


class ReversalLockOrderTests(TestCase):
    """البند 2: ترتيب الأقفال في العكس يطابق ترتيب الإقفال/إعادة الفتح."""

    def setUp(self):
        self.company, self.user = make_company()
        self.entry = post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 5, 10),
            description="قيد اختبار",
            lines=[
                {"account": get_account(self.company, "1000"), "debit": Decimal("100"), "credit": Decimal("0")},
                {"account": get_account(self.company, "4000"), "debit": Decimal("0"), "credit": Decimal("100")},
            ],
            confirm_negative_treasury=True,
        )

    def test_period_locks_are_taken_before_the_entry_lock(self):
        recorded = []
        original = QuerySet.select_for_update

        def spy(queryset, *args, **kwargs):
            model = queryset.model.__name__
            if model in ("FiscalYear", "Period", "JournalEntry") and (not recorded or recorded[-1] != model):
                recorded.append(model)
            return original(queryset, *args, **kwargs)

        with mock.patch.object(QuerySet, "select_for_update", spy):
            reverse_journal(self.entry, created_by=self.user)

        self.assertIn("JournalEntry", recorded, recorded)
        first_period = min(
            (recorded.index(name) for name in ("FiscalYear", "Period") if name in recorded),
            default=None,
        )
        self.assertIsNotNone(first_period, recorded)
        self.assertLess(
            first_period,
            recorded.index("JournalEntry"),
            f"قفل القيد سُبق بقفل السنة/الفترة وإلا تعارض مع إعادة فتح السنة: {recorded}",
        )


class StoredOpeningUnderConcurrentMonthsTests(TransactionTestCase):
    """البند 3: افتتاح الشهر اللاحق لا يبقى قديمًا تحت ترحيل متزامن."""

    serialized_rollback = True

    def test_later_month_opening_waits_for_the_earlier_month(self):
        company, user = make_company()
        _drop_period_rows(company)
        cash = get_account(company, "1000")
        revenue = get_account(company, "4000")
        jan = datetime.date(2026, 1, 10)
        feb = datetime.date(2026, 2, 10)
        reached = threading.Event()
        feb_done = threading.Event()
        results = []

        import accounting.services as accounting_services

        real_propagate = accounting_services._propagate_period_delta

        def slow_propagate(entry, company_arg, first, last, *, fiscal_years=None):
            if threading.current_thread().name == "jan-thread" and not reached.is_set():
                reached.set()
                feb_done.wait(timeout=2)
            return real_propagate(entry, company_arg, first, last, fiscal_years=fiscal_years)

        def post(entry_date, amount, label):
            try:
                post_journal(
                    company=company,
                    entry_date=entry_date,
                    description=label,
                    lines=[
                        {"account": cash, "debit": amount, "credit": Decimal("0")},
                        {"account": revenue, "debit": Decimal("0"), "credit": amount},
                    ],
                    confirm_negative_treasury=True,
                )
                results.append((label, "ok"))
            except Exception as exc:  # noqa: BLE001 - نتيجة الاختبار
                results.append((label, type(exc).__name__))
            finally:
                connection.close()

        def jan_worker():
            post(jan, Decimal("500"), "jan")

        def feb_worker():
            reached.wait(timeout=10)
            post(feb, Decimal("700"), "feb")
            feb_done.set()

        with mock.patch.object(accounting_services, "_propagate_period_delta", slow_propagate):
            threads = [
                threading.Thread(target=jan_worker, name="jan-thread"),
                threading.Thread(target=feb_worker, name="feb-thread"),
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=60)

        self.assertEqual(sorted(r[1] for r in results), ["ok", "ok"], results)
        jan_row = AccountPeriodBalance.objects.get(company=company, account=cash, year=2026, month=1)
        feb_row = AccountPeriodBalance.objects.get(company=company, account=cash, year=2026, month=2)
        self.assertEqual(jan_row.closing, Decimal("500.00"))
        self.assertEqual(
            feb_row.opening,
            jan_row.closing,
            "افتتاح فبراير بُني على إقفال يناير قبل أن يدخل قيده في الأرصدة",
        )
        self.assertEqual(feb_row.closing, Decimal("1200.00"))


class BudgetOverrunRaceTests(TransactionTestCase):
    """البند 4: قيدان متزامنان لا يتجاوزان الموازنة معًا بلا تأكيد."""

    serialized_rollback = True

    def test_concurrent_postings_cannot_pass_the_budget_silently(self):
        company, user = make_company()
        fiscal_year = create_fiscal_year(company, 2026)
        _drop_period_rows(company, drop_years=False)
        expense = get_account(company, "6000")
        cash = get_account(company, "1000")
        BudgetLine.objects.create(
            company=company,
            fiscal_year=fiscal_year,
            account=expense,
            month=3,
            amount=Decimal("1000"),
        )
        barrier = threading.Barrier(2)
        results = []
        import accounting.services as accounting_services

        real_warnings = accounting_services._budget_overrun_warnings

        def slow_warnings(company_arg, entry_date, prepared, fiscal_years=None, entry_branch=None):
            # كلا الترحيلين يقرأ الفعلي قبل أن يثبّت أحدهما: التزامن الذي
            # كان يسمح لقيدين تحت الموازنة بالمرور معًا فوقها.
            if not getattr(threading.current_thread(), "_barrier_done", False):
                try:
                    barrier.wait(timeout=4)
                except threading.BrokenBarrierError:
                    pass
                threading.current_thread()._barrier_done = True
            return real_warnings(
                company_arg, entry_date, prepared, fiscal_years=fiscal_years, entry_branch=entry_branch
            )

        def worker(amount):
            try:
                post_journal(
                    company=company,
                    entry_date=datetime.date(2026, 3, 10),
                    description=f"مصروف متزامن {amount}",
                    lines=[
                        {"account": expense, "debit": amount, "credit": Decimal("0")},
                        {"account": cash, "debit": Decimal("0"), "credit": amount},
                    ],
                    confirm_negative_treasury=True,
                    confirm_budget_overrun=False,
                )
                results.append("ok")
            except BudgetOverrunConfirmationRequired:
                results.append("overrun")
            except Exception as exc:  # noqa: BLE001 - نتيجة الاختبار
                results.append(type(exc).__name__)
            finally:
                connection.close()

        with mock.patch.object(accounting_services, "_budget_overrun_warnings", slow_warnings):
            threads = [threading.Thread(target=worker, args=(Decimal("600"),)) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=60)

        self.assertEqual(sorted(results), ["ok", "overrun"], results)
        self.assertEqual(
            JournalEntry.objects.filter(company=company, entry_date=datetime.date(2026, 3, 10)).count(),
            1,
        )


class InactiveAccountTests(TestCase):
    """البند 6: التعطيل يوقف الإسناد الجديد ولا يمنع عكس القديم أو الإقفال."""

    def setUp(self):
        self.company, self.user = make_company()
        self.cash = get_account(self.company, "1000")
        self.expense = get_account(self.company, "6000")

    def _post_expense(self, entry_date):
        return post_journal(
            company=self.company,
            entry_date=entry_date,
            description="مصروف اختبار",
            lines=[
                {"account": self.expense, "debit": Decimal("100"), "credit": Decimal("0")},
                {"account": self.cash, "debit": Decimal("0"), "credit": Decimal("100")},
            ],
            confirm_negative_treasury=True,
        )

    def test_reversing_an_entry_on_a_deactivated_account_is_allowed(self):
        entry = self._post_expense(datetime.date(2026, 4, 10))
        self.expense.is_active = False
        self.expense.save(update_fields=["is_active"])

        reversal = reverse_journal(entry, created_by=self.user)

        entry.refresh_from_db()
        self.assertEqual(entry.status, JournalEntry.Status.REVERSED)
        self.assertEqual(reversal.status, JournalEntry.Status.POSTED)

    def test_closing_a_year_with_a_deactivated_pl_account_is_allowed(self):
        fiscal_year = create_fiscal_year(self.company, 2025)
        self._post_expense(datetime.date(2025, 6, 10))
        self.expense.is_active = False
        self.expense.save(update_fields=["is_active"])

        closed_year, closing_entry = close_fiscal_year(self.company, fiscal_year, user=self.user)

        self.assertTrue(closed_year.is_closed)
        self.assertIsNotNone(closing_entry)
