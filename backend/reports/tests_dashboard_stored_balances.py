"""لوحة التحكم: الأرصدة المخزّنة تُستخدم لـ«من البداية حتى تاريخ»، وقائمة
الدخل لا تحسب أرصدة أول المدة التي لا تقرأها.

الحارسان هنا يحميان قرارين في `accounting.services.trial_balance`:
  1. `date_from=None` مع تاريخ داخل شهر: تُقرأ الأشهر الكاملة من الأرصدة
     المخزّنة والشهر الجزئي حيًّا — بدل تجميع الدفتر كله. الناتج نفسه.
  2. `with_opening=False` (تستدعيه قائمة الدخل): لا استعلام لحركة ما قبل
     الفترة، لأن القائمة تقرأ حركة الفترة وحدها. الأرقام نفسها.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from accounting.services import get_or_create_account, post_journal, recompute_all_balances, trial_balance
from reports.services import dashboard_summary, income_statement, monthly_income_totals
from reports.tests import make_company


class StoredHistoryTrialBalanceTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.year = timezone.localdate().year
        # حركة في ثلاثة أشهر متتالية: يناير/فبراير/مارس من السنة الحالية.
        for month, amount in ((1, Decimal("1000")), (2, Decimal("2500")), (3, Decimal("700"))):
            post_journal(
                company=self.company,
                entry_date=datetime.date(self.year, month, 5),
                description=f"قيد شهر {month}",
                lines=[
                    {"account": get_or_create_account(self.company, "1000"), "debit": amount, "credit": 0},
                    {"account": get_or_create_account(self.company, "4000"), "debit": 0, "credit": amount},
                ],
                created_by=self.user,
                confirm_negative_treasury=True,
            )
        recompute_all_balances(self.company)

    def _rows(self, result):
        return {row["code"]: (row["opening_balance"], row["debit"], row["credit"]) for row in result["rows"]}

    def test_from_history_matches_live_calculation(self):
        """«من البداية حتى منتصف شهر» من الأرصدة المخزّنة = الحساب الحي."""
        as_of = datetime.date(self.year, 3, 15)
        stored = trial_balance(self.company, date_to=as_of, prefer_stored_history=True)
        # exclude_closing يفرض الحساب الحي من السطور (لا قيود إقفال في العينة).
        live = trial_balance(self.company, date_to=as_of, exclude_closing=True)
        self.assertEqual(self._rows(stored), self._rows(live))
        self.assertEqual(stored["totals"], live["totals"])

    def test_from_history_at_month_end_matches_live(self):
        as_of = datetime.date(self.year, 3, 31)
        stored = trial_balance(self.company, date_to=as_of, prefer_stored_history=True)
        live = trial_balance(self.company, date_to=as_of, exclude_closing=True)
        self.assertEqual(self._rows(stored), self._rows(live))

    def test_income_statement_ignores_prior_period_opening(self):
        """قائمة دخل شهر تعرض حركة الشهر وحده ولو كان قبله رصيد افتتاحي."""
        start = datetime.date(self.year, 3, 1)
        end = datetime.date(self.year, 3, 31)
        statement = income_statement(self.company, start, end)
        self.assertEqual(Decimal(statement["revenue"]), Decimal("700.00"))
        # نفس الاستدعاء مع حساب أرصدة أول المدة (المسار القديم) — نفس الأرقام.
        rows = trial_balance(self.company, date_from=start, date_to=end, exclude_closing=True, with_opening=True)[
            "rows"
        ]
        live_revenue = sum(
            (Decimal(row["credit"]) - Decimal(row["debit"]) for row in rows if row["kind"] == "revenue"),
            Decimal("0"),
        )
        self.assertEqual(Decimal(statement["revenue"]), live_revenue.quantize(Decimal("0.01")))

    def test_dashboard_unchanged_after_stored_history(self):
        """اللوحة كاملة: نفس مخرجات ميزان المراجعة المخزّن والحساب الحي."""
        today = timezone.localdate()
        payload = dashboard_summary(self.company)
        stored = trial_balance(self.company, date_to=today, prefer_stored_history=True)
        live = trial_balance(self.company, date_to=today, exclude_closing=True)
        self.assertEqual(Decimal(payload["trial_balance_totals"]["debit"]), Decimal(live["totals"]["debit"]))
        self.assertEqual(Decimal(payload["trial_balance_totals"]["credit"]), Decimal(live["totals"]["credit"]))
        self.assertEqual(self._rows(stored), self._rows(live))


class MonthlyTotalsStoredTests(TestCase):
    """تجميع الرسم الشهري من الأرصدة المخزّنة = التجميع الحي."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.year = timezone.localdate().year
        for month, revenue, expense in ((1, Decimal("900"), Decimal("300")), (2, Decimal("1500"), Decimal("700"))):
            post_journal(
                company=self.company,
                entry_date=datetime.date(self.year, month, 10),
                description="إيراد",
                lines=[
                    {"account": get_or_create_account(self.company, "1000"), "debit": revenue, "credit": 0},
                    {"account": get_or_create_account(self.company, "4000"), "debit": 0, "credit": revenue},
                ],
                created_by=self.user,
                confirm_negative_treasury=True,
            )
            post_journal(
                company=self.company,
                entry_date=datetime.date(self.year, month, 12),
                description="مصروف",
                lines=[
                    {"account": get_or_create_account(self.company, "6000"), "debit": expense, "credit": 0},
                    {"account": get_or_create_account(self.company, "1000"), "debit": 0, "credit": expense},
                ],
                created_by=self.user,
                confirm_negative_treasury=True,
            )
        # حركة في الشهر الثالث بعد منتصفه فقط: نطاق ينتهي ١٥/٣ يجب ألا يراها.
        post_journal(
            company=self.company,
            entry_date=datetime.date(self.year, 3, 20),
            description="إيراد متأخر",
            lines=[
                {"account": get_or_create_account(self.company, "1000"), "debit": Decimal("5000"), "credit": 0},
                {"account": get_or_create_account(self.company, "4000"), "debit": 0, "credit": Decimal("5000")},
            ],
            created_by=self.user,
            confirm_negative_treasury=True,
        )
        recompute_all_balances(self.company)

    def _live(self, start, end):
        from django.db.models import Sum

        from accounting.services import effective_journal_lines

        out = {}
        rows = (
            effective_journal_lines(self.company)
            .exclude(entry__source_type="closing")
            .filter(entry__entry_date__gte=start, entry__entry_date__lte=end)
            .values("account__kind")
            .annotate(debit=Sum("debit"), credit=Sum("credit"))
        )
        for row in rows:
            if row["account__kind"] == "revenue":
                out["revenue"] = out.get("revenue", Decimal("0")) + (row["credit"] - row["debit"])
            elif row["account__kind"] == "expense":
                out["expenses"] = out.get("expenses", Decimal("0")) + (row["debit"] - row["credit"])
        return out

    def test_partial_month_uses_live_days_only(self):
        """نطاق ينتهي ١٥/٣ لا يحتسب حركة ٢٠/٣ — الشهر الجزئي حيًّا."""
        start = datetime.date(self.year, 1, 1)
        end = datetime.date(self.year, 3, 15)
        monthly = monthly_income_totals(self.company, start, end)
        march = monthly.get(f"{self.year}-03", {"revenue": Decimal("0"), "expenses": Decimal("0")})
        self.assertEqual(Decimal(march["revenue"]), Decimal("0.00"))
        self.assertEqual(Decimal(march["expenses"]), Decimal("0.00"))
        feb = monthly.get(f"{self.year}-02", {})
        self.assertEqual(Decimal(feb["revenue"]), Decimal("1500.00"))
        self.assertEqual(Decimal(feb["expenses"]), Decimal("700.00"))

    def test_full_months_match_live(self):
        start = datetime.date(self.year, 1, 1)
        end = datetime.date(self.year, 3, 31)
        monthly = monthly_income_totals(self.company, start, end)
        live = self._live(start, end)
        total_revenue = sum((Decimal(v["revenue"]) for v in monthly.values()), Decimal("0"))
        total_expenses = sum((Decimal(v["expenses"]) for v in monthly.values()), Decimal("0"))
        self.assertEqual(total_revenue, live["revenue"].quantize(Decimal("0.01")))
        self.assertEqual(total_expenses, live["expenses"].quantize(Decimal("0.01")))


class MonthlyTotalsGuardTests(TestCase):
    """شرطا الرجوع للحساب الحي في مسار الأرصدة المخزّنة.

    الخطورة هنا صامتة: رسم يقرأ أرصدة ناقصة بلا أي خطأ. كل شرط له تست
    يثبت أنه يعمل، وأن الدالة العامة ترجع نفس أرقام الحساب الحي.
    """

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.year = timezone.localdate().year
        for month in (1, 2):
            post_journal(
                company=self.company,
                entry_date=datetime.date(self.year, month, 8),
                description="إيراد",
                lines=[
                    {"account": get_or_create_account(self.company, "1000"), "debit": Decimal("400"), "credit": 0},
                    {"account": get_or_create_account(self.company, "4000"), "debit": 0, "credit": Decimal("400")},
                ],
                created_by=self.user,
                confirm_negative_treasury=True,
            )
        recompute_all_balances(self.company)
        self.start = datetime.date(self.year, 1, 1)
        self.end = datetime.date(self.year, 2, 28)

    def _live_total(self):
        from django.db.models import Sum

        from accounting.services import effective_journal_lines

        rows = (
            effective_journal_lines(self.company)
            .exclude(entry__source_type="closing")
            .filter(entry__entry_date__gte=self.start, entry__entry_date__lte=self.end)
            .values("account__kind")
            .annotate(debit=Sum("debit"), credit=Sum("credit"))
        )
        revenue = Decimal("0")
        for row in rows:
            if row["account__kind"] == "revenue":
                revenue += (row["credit"] or 0) - (row["debit"] or 0)
        return revenue.quantize(Decimal("0.01"))

    def test_closing_entry_in_range_falls_back_to_live(self):
        """قيد إقفال في النطاق: الأرصدة المخزّنة تشمله والحي يستبعده."""
        from reports.services import _monthly_totals_from_stored

        post_journal(
            company=self.company,
            entry_date=datetime.date(self.year, 2, 28),
            description="قيد إقفال",
            source_type="closing",
            lines=[
                {"account": get_or_create_account(self.company, "4000"), "debit": Decimal("800"), "credit": 0},
                {"account": get_or_create_account(self.company, "3200"), "debit": 0, "credit": Decimal("800")},
            ],
            created_by=self.user,
            confirm_negative_treasury=True,
        )
        recompute_all_balances(self.company)
        self.assertIsNone(_monthly_totals_from_stored(self.company, self.start, self.end))
        monthly = monthly_income_totals(self.company, self.start, self.end)
        total = sum((Decimal(v["revenue"]) for v in monthly.values()), Decimal("0"))
        self.assertEqual(total, self._live_total())

    def test_active_month_without_stored_rows_falls_back_to_live(self):
        """شهر فيه حركة بلا صفوف مخزّنة: الأرصدة ناقصة ← الحساب الحي."""
        from accounting.models import AccountPeriodBalance
        from reports.services import _monthly_totals_from_stored

        AccountPeriodBalance.objects.filter(company=self.company, year=self.year, month=2).delete()
        self.assertIsNone(_monthly_totals_from_stored(self.company, self.start, self.end))
        monthly = monthly_income_totals(self.company, self.start, self.end)
        total = sum((Decimal(v["revenue"]) for v in monthly.values()), Decimal("0"))
        self.assertEqual(total, self._live_total())


class ArAgingQueryCountTests(TestCase):
    """أعمار الذمم تقرأ صفوفًا خفيفة — لا استعلام لكل فاتورة.

    التغيير الذي جعل الأعمار تقرأ أعمدة الحساب بدل كائن الفاتورة الكامل
    قد ينقلب إلى N+1 صامت لو أضاف أحدهم حقلًا غير محمّل. هذا الحارس يمنع
    ذلك: عدد الاستعلامات لا يتغيّر بزيادة عدد الفواتير.
    """

    def setUp(self):
        from partners.models import Customer
        from retail.models import SalesInvoice

        self.company, self.branch, self.user = make_company()
        self.today = timezone.localdate()
        self.customers = [
            Customer.objects.create(company=self.company, name=f"عميل أعمار {i}", opening_balance=Decimal("0"))
            for i in range(5)
        ]
        self._add_invoices(SalesInvoice, 0, 20)

    def _add_invoices(self, SalesInvoice, start, count):
        rows = []
        for i in range(start, start + count):
            rows.append(
                SalesInvoice(
                    company=self.company,
                    branch=self.branch,
                    customer=self.customers[i % len(self.customers)],
                    number=f"AGE-{i:05d}",
                    invoice_date=self.today - datetime.timedelta(days=i % 40),
                    due_date=self.today + datetime.timedelta(days=30 - (i % 40)),
                    status=SalesInvoice.Status.POSTED,
                    payment_method=SalesInvoice.PaymentMethod.CREDIT,
                    subtotal=Decimal("100"),
                    tax_total=Decimal("14"),
                    total=Decimal("114"),
                    created_by=self.user,
                )
            )
        SalesInvoice.objects.bulk_create(rows, batch_size=500)

    def test_query_count_does_not_grow_with_invoices(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from reports.services import ar_aging
        from retail.models import SalesInvoice

        with CaptureQueriesContext(connection) as first:
            ar_aging(self.company, self.today)
        self._add_invoices(SalesInvoice, 20, 40)
        with CaptureQueriesContext(connection) as second:
            ar_aging(self.company, self.today)
        self.assertLessEqual(
            len(second.captured_queries),
            len(first.captured_queries),
            "عدد استعلامات الأعمار كبر مع عدد الفواتير — راجع _InvoiceRow",
        )
