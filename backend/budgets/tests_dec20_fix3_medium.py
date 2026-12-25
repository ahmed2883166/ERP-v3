"""دفعة 3 — بنود موازنة متوسطة: م-7 تراكمي/سنوي، م-9 حارس اختياري،
م-10 نسخ/توزيع، م-12 حدود سنة منتصف الشهر، م-13 سالب عكسي،
م-15 عملة وسعر مخطط وتفكيك انحراف، ن-2 افتتاحي خارج الحارس.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import BudgetOverrunConfirmationRequired, get_account, post_journal
from budgets.models import BudgetLine
from budgets.services import budget_vs_actual
from budgets.tests import make_company
from core.models import Currency, FiscalYear
from core.services import build_periods, create_fiscal_year

D = Decimal


class Fix3BudgetMediumTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.fy = create_fiscal_year(self.company, 2026)
        self.expense = get_account(self.company, "6000")
        self.revenue = get_account(self.company, "4000")
        self.cash = get_account(self.company, "1000")
        self.supplier = get_account(self.company, "2000")

    def _line(self, account, month, amount, **kwargs):
        return BudgetLine.objects.create(
            company=self.company, fiscal_year=self.fy, account=account, month=month, amount=D(amount), **kwargs
        )

    def _post(self, debit_account, credit_account, amount, day, month=1, **kwargs):
        return post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=datetime.date(2026, month, day),
            description="قيد اختبار دفعة 3",
            lines=[
                {"account": debit_account, "debit": D(amount), "credit": D("0")},
                {"account": credit_account, "debit": D("0"), "credit": D(amount)},
            ],
            confirm_negative_treasury=True,
            **kwargs,
        )

    # م-7: تراكمي — يناير صفر وفبراير 15,000 على 10,000 شهريًا لا تحذير.
    def test_cumulative_basis_does_not_warn_within_year_to_date_cap(self):
        self._line(self.expense, 1, "10000", control_basis="cumulative")
        self._line(self.expense, 2, "10000", control_basis="cumulative")
        self._post(self.expense, self.cash, "15000", 15, month=2)
        with self.assertRaises(BudgetOverrunConfirmationRequired) as ctx:
            self._post(self.expense, self.cash, "6000", 16, month=2)
        warning = ctx.exception.warnings[0]
        self.assertEqual(warning["budget_amount"], D("20000.00"))
        self.assertEqual(warning["actual_before"], D("15000.00"))
        self.assertEqual(warning["control_basis"], "cumulative")

    # م-7: سنوي — سقف السنة كلها يحرس شهرًا بلا سطر شهري.
    def test_annual_basis_caps_whole_year(self):
        for month in range(1, 13):
            self._line(self.expense, month, "10000", control_basis="annual")
        self._post(self.expense, self.cash, "50000", 15, month=1)
        with self.assertRaises(BudgetOverrunConfirmationRequired) as ctx:
            self._post(self.expense, self.cash, "80000", 16, month=1)
        self.assertEqual(ctx.exception.warnings[0]["budget_amount"], D("120000.00"))
        self.assertEqual(ctx.exception.warnings[0]["control_basis"], "annual")

    # م-9: حارس إيراد مفعَّل اختيارًا، والتلقائي لا يحرسه.
    def test_revenue_guard_only_when_enabled(self):
        self._line(self.revenue, 1, "10000")
        self._post(self.cash, self.revenue, "15000", 15)
        self._line(self.revenue, 2, "10000", guard_mode="on")
        with self.assertRaises(BudgetOverrunConfirmationRequired):
            self._post(self.cash, self.revenue, "15000", 15, month=2)

    # م-9: حارس التزام مفعَّل يقيس الرصيد الختامي.
    def test_liability_guard_when_enabled_measures_closing_balance(self):
        self._line(self.supplier, 1, "10000", guard_mode="on")
        with self.assertRaises(BudgetOverrunConfirmationRequired) as ctx:
            self._post(self.expense, self.supplier, "15000", 15)
        self.assertEqual(ctx.exception.warnings[0]["account_code"], "2000")
        self.assertEqual(ctx.exception.warnings[0]["basis_ar"], "الرصيد الختامي")

    # م-9: إيقاف سطر مصروف.
    def test_guard_off_disables_expense_line(self):
        self._line(self.expense, 1, "1000", guard_mode="off")
        self._post(self.expense, self.cash, "50000", 15)

    # ن-2: افتتاحي 12,000 + صرف 1,000 على موازنة 10,000 بلا تحذير وهمي.
    def test_opening_entry_not_in_guard_actual(self):
        self._line(self.expense, 1, "10000")
        self._post(self.expense, self.cash, "12000", 10, source_type="opening", confirm_budget_overrun=True)
        self._post(self.expense, self.cash, "1000", 15)
        with self.assertRaises(BudgetOverrunConfirmationRequired) as ctx:
            self._post(self.expense, self.cash, "9500", 16)
        self.assertEqual(ctx.exception.warnings[0]["actual_before"], D("1000.00"))

    # م-13: سالب بلا إعلان عكسي مرفوض، وبإعلان مقبول ويحرس بالاتجاه السالب.
    def test_negative_budget_contra_only_and_guards_downward(self):
        resp = self.client.post(
            "/api/budgets/lines/",
            {"fiscal_year": self.fy.pk, "account": self.expense.pk, "month": 1, "amount": "-20000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        resp = self.client.post(
            "/api/budgets/lines/",
            {
                "fiscal_year": self.fy.pk,
                "account": self.expense.pk,
                "month": 1,
                "amount": "-20000",
                "allow_negative": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        # خصومات 25,000 (دائن مصروف) تتجاوز مخطط −20,000 سلبًا.
        with self.assertRaises(BudgetOverrunConfirmationRequired) as ctx:
            self._post(self.cash, self.expense, "25000", 15)
        self.assertEqual(ctx.exception.warnings[0]["budget_amount"], D("-20000.00"))
        self.assertEqual(ctx.exception.warnings[0]["overrun_amount"], D("5000.00"))

    # م-10: توزيع سنوي يجمع للسنوي تمامًا.
    def test_distribute_annual_sums_exactly(self):
        resp = self.client.post(
            "/api/budgets/lines/distribute-annual/",
            {"fiscal_year": self.fy.pk, "account": "6000", "annual_amount": "100000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        amounts = list(
            BudgetLine.objects.filter(company=self.company, fiscal_year=self.fy, account=self.expense)
            .order_by("month")
            .values_list("amount", flat=True)
        )
        self.assertEqual(len(amounts), 12)
        self.assertEqual(sum(amounts), D("100000.00"))
        self.assertEqual(amounts[0], D("8333.33"))
        self.assertEqual(amounts[-1], D("8333.37"))

    # م-10: نسخ سنة بنسبة نمو، وبلا كتابة فوق قائم إلا صراحة.
    def test_copy_year_with_growth_and_no_silent_overwrite(self):
        self._line(self.expense, 1, "10000")
        self._line(self.expense, 2, "20000", control_basis="cumulative")
        target = create_fiscal_year(self.company, 2027)
        BudgetLine.objects.create(
            company=self.company, fiscal_year=target, account=self.expense, month=1, amount=D("999")
        )
        resp = self.client.post(
            "/api/budgets/lines/copy-year/",
            {"source_fiscal_year": self.fy.pk, "target_fiscal_year": target.pk, "growth_pct": "10"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["copied"], 1)
        self.assertEqual(resp.data["skipped"], 1)
        feb = BudgetLine.objects.get(company=self.company, fiscal_year=target, account=self.expense, month=2)
        self.assertEqual(feb.amount, D("22000.00"))
        self.assertEqual(feb.control_basis, "cumulative")
        jan = BudgetLine.objects.get(company=self.company, fiscal_year=target, account=self.expense, month=1)
        self.assertEqual(jan.amount, D("999.00"))
        resp = self.client.post(
            "/api/budgets/lines/copy-year/",
            {
                "source_fiscal_year": self.fy.pk,
                "target_fiscal_year": target.pk,
                "growth_pct": "10",
                "overwrite": True,
            },
            format="json",
        )
        self.assertEqual(resp.data["updated"], 2)
        jan.refresh_from_db()
        self.assertEqual(jan.amount, D("11000.00"))

    # م-15: عملة وسعر مخطط، وتفكيك انحراف سعر/كمية في التقرير.
    def test_currency_budget_and_variance_decomposition(self):
        usd, _ = Currency.objects.get_or_create(code="USD", defaults={"name_ar": "دولار"})
        resp = self.client.post(
            "/api/budgets/lines/",
            {
                "fiscal_year": self.fy.pk,
                "account": self.expense.pk,
                "month": 1,
                "currency": usd.pk,
                "amount_fc": "1000",
                "planned_rate": "50",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(D(resp.data["amount"]), D("50000.00"))
        # فعلي 1,200 دولار بسعر 60 = 72,000 أساسي.
        post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=datetime.date(2026, 1, 15),
            description="مصروف بالدولار",
            currency=usd,
            exchange_rate=D("60"),
            lines=[
                {"account": self.expense, "debit_fc": D("1200"), "credit_fc": D("0")},
                {"account": self.cash, "debit_fc": D("0"), "credit_fc": D("1200")},
            ],
            confirm_negative_treasury=True,
            confirm_budget_overrun=True,
        )
        report = budget_vs_actual(self.company, self.fy, up_to_month=1)
        row = next(r for r in report["rows"] if r["account_code"] == "6000")
        self.assertEqual(row["currency_code"], "USD")
        self.assertEqual(row["budgeted_fc"], "1000.00")
        self.assertEqual(row["actual_fc"], "1200.00")
        # كمية: (1200−1000)×50 = 10,000 · سعر: 72,000 − 1200×50 = 12,000
        self.assertEqual(row["quantity_variance"], "10000.00")
        self.assertEqual(row["rate_variance"], "12000.00")
        self.assertEqual(D(row["quantity_variance"]) + D(row["rate_variance"]), D(row["variance"]))

    # م-12: سنة تبدأ 15 يوليو — فعلي قبل بدايتها لا يدخل شهرها الأول.
    def test_mid_month_fiscal_year_clips_first_month(self):
        prior = FiscalYear.objects.create(
            company=self.company,
            name="2025/2026",
            start_date=datetime.date(2025, 7, 15),
            end_date=datetime.date(2026, 7, 14),
        )
        build_periods(prior)
        fy = FiscalYear.objects.create(
            company=self.company,
            name="2026/2027",
            start_date=datetime.date(2026, 7, 15),
            end_date=datetime.date(2027, 7, 14),
        )
        build_periods(fy)
        BudgetLine.objects.create(
            company=self.company, fiscal_year=fy, account=self.expense, month=1, amount=D("10000")
        )
        # صرف 9,000 في 10 يوليو (سنة سابقة) ثم 5,000 في 20 يوليو.
        post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=datetime.date(2026, 7, 10),
            description="قبل بداية السنة",
            lines=[
                {"account": self.expense, "debit": D("9000"), "credit": D("0")},
                {"account": self.cash, "debit": D("0"), "credit": D("9000")},
            ],
            confirm_negative_treasury=True,
            confirm_budget_overrun=True,
        )
        post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=datetime.date(2026, 7, 20),
            description="داخل الشهر الأول",
            lines=[
                {"account": self.expense, "debit": D("5000"), "credit": D("0")},
                {"account": self.cash, "debit": D("0"), "credit": D("5000")},
            ],
            confirm_negative_treasury=True,
        )
        report = budget_vs_actual(self.company, fy, up_to_month=1)
        row = next(r for r in report["rows"] if r["account_code"] == "6000")
        self.assertEqual(report["date_from"], "2026-07-15")
        self.assertEqual(row["actual"], "5000.00")
        self.assertFalse(row["overrun"])

    # تكامل م-1×م-7/م-10: لقطة الاعتماد تحمل أساس الرقابة فيحرس
    # السنوي بعد الاعتماد، والنسخ/التوزيع لا يدخلان سنة مقفلة.
    def test_approved_snapshot_carries_basis_and_lock_blocks_copy_distribute(self):
        from budgets.models import BudgetApprovedLine
        from budgets.services import approve_budget

        for month in range(1, 13):
            self._line(self.expense, month, "10000", control_basis="annual", guard_mode="auto")
        approve_budget(self.company, self.fy, user=self.user)
        snapshot = BudgetApprovedLine.objects.filter(company=self.company, fiscal_year=self.fy)
        self.assertEqual(snapshot.count(), 12)
        self.assertTrue(all(line.control_basis == "annual" for line in snapshot))
        with self.assertRaises(BudgetOverrunConfirmationRequired) as ctx:
            self._post(self.expense, self.cash, "130000", 15, month=1)
        self.assertEqual(ctx.exception.warnings[0]["budget_amount"], D("120000.00"))
        self.assertEqual(ctx.exception.warnings[0]["control_basis"], "annual")
        report = budget_vs_actual(self.company, self.fy, up_to_month=1)
        row = next(r for r in report["rows"] if r["account_code"] == "6000")
        self.assertEqual(row["budgeted"], "10000.00")
        target = create_fiscal_year(self.company, 2027)
        BudgetLine.objects.create(
            company=self.company, fiscal_year=target, account=self.expense, month=1, amount=D("5000")
        )
        resp = self.client.post(
            "/api/budgets/lines/copy-year/",
            {"source_fiscal_year": target.pk, "target_fiscal_year": self.fy.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        resp = self.client.post(
            "/api/budgets/lines/distribute-annual/",
            {"fiscal_year": self.fy.pk, "account": "6000", "annual_amount": "120000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
