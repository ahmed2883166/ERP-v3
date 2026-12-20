"""بندان في الموازنات (٢٠ ديسمبر ٢٠٢٦) — ١٧٢ (فترة مستقلة ومقارنة) و١٧٦ (هوية الفروع مع الافتتاحي).

١٧٢ التقرير كان سنويًا تراكميًا حتى شهر فقط. الآن: ربع مستقل
     (`quarter=1..4`)، أي مدى (`month_from`/`month_to`) ومنه الشهر الواحد،
     وفترة مقارنة (`compare`) تُضيف لكل سطر مخطط/فعلي/فرق/نسبة تغيّر
     الفترة السابقة. التراكمي القديم (`up_to_month`) باقٍ كما هو.

١٧٦ فصل فرع/بلا فرع واستبعاد الافتتاحي كانا في الكود بلا تست يغطي
     سيناريو ١٢٬٠٠٠: قيد افتتاحي على حساب مصروف. العيب اللي التست كشفه:
     `unbranched_qs` كان يستبعد الإقفال وحده دون الافتتاحي، فيظهر الافتتاحي
     في عمود «بلا فرع» وهو غير محسوب في فعلي الشركة — فتنكسر الهوية
     «مجموع الفروع + بلا فرع = إجمالي الشركة». أُصلح باستبعاد الافتتاحي
     هناك كمان (نفس أساس حركة الفعلي).
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, post_journal
from budgets.models import BudgetLine
from budgets.services import budget_vs_actual
from budgets.tests import make_company
from core.services import create_fiscal_year

REPORT_URL = "/api/budgets/report/"


class PeriodWindowTests(TestCase):
    """بند ١٧٢ — شهر/ربع مستقل ومقارنة بين فترتين."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.fy = create_fiscal_year(self.company, 2026)
        self.expense = get_account(self.company, "6000")
        self.other = get_account(self.company, "6100")
        self.cash = get_account(self.company, "1000")
        for month, amount in ((1, "100"), (2, "200"), (3, "300"), (4, "400")):
            BudgetLine.objects.create(
                company=self.company,
                fiscal_year=self.fy,
                account=self.expense,
                month=month,
                amount=Decimal(amount),
            )

    def _spend(self, account, amount, month):
        post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=datetime.date(2026, month, 10),
            description="مصروف",
            lines=[
                {"account": account, "debit": Decimal(amount), "credit": Decimal("0")},
                {"account": self.cash, "debit": Decimal("0"), "credit": Decimal(amount)},
            ],
            confirm_negative_treasury=True,
            confirm_budget_overrun=True,
        )

    def _row(self, payload, code="6000"):
        return {row["account_code"]: row for row in payload["rows"]}[code]

    def test_single_month_window(self):
        self._spend(self.expense, "50", 1)
        self._spend(self.expense, "150", 2)
        self._spend(self.expense, "250", 3)

        payload = budget_vs_actual(self.company, self.fy, month_from=2, month_to=2)
        row = self._row(payload)

        self.assertEqual(payload["period"]["months"], [2])
        self.assertEqual(payload["period"]["date_from"], "2026-02-01")
        self.assertEqual(payload["period"]["date_to"], "2026-02-28")
        self.assertEqual(row["budgeted"], "200.00")
        self.assertEqual(row["actual"], "150.00")
        self.assertEqual(payload["totals"]["expense"]["actual"], "150.00")

    def test_quarter_window_is_independent(self):
        self._spend(self.expense, "50", 1)
        self._spend(self.expense, "150", 2)
        self._spend(self.expense, "350", 4)

        payload = budget_vs_actual(self.company, self.fy, quarter=1)
        row = self._row(payload)

        self.assertEqual(payload["period"]["months"], [1, 2, 3])
        self.assertEqual(payload["period"]["date_to"], "2026-03-31")
        self.assertEqual(row["budgeted"], "600.00")
        self.assertEqual(row["actual"], "200.00")

        second = budget_vs_actual(self.company, self.fy, quarter=2)
        self.assertEqual(self._row(second)["budgeted"], "400.00")
        self.assertEqual(self._row(second)["actual"], "350.00")

    def test_cumulative_window_unchanged(self):
        self._spend(self.expense, "50", 1)
        self._spend(self.expense, "150", 2)

        payload = budget_vs_actual(self.company, self.fy, up_to_month=2)

        self.assertEqual(payload["period"]["months"], [1, 2])
        self.assertEqual(self._row(payload)["budgeted"], "300.00")
        self.assertEqual(self._row(payload)["actual"], "200.00")

    def test_compare_two_periods(self):
        self._spend(self.expense, "50", 1)
        self._spend(self.expense, "150", 2)
        self._spend(self.expense, "350", 4)

        payload = budget_vs_actual(self.company, self.fy, quarter=2, compare={"quarter": 1})
        row = self._row(payload)

        self.assertEqual(row["budgeted"], "400.00")
        self.assertEqual(row["actual"], "350.00")
        self.assertEqual(row["prior_budgeted"], "600.00")
        self.assertEqual(row["prior_actual"], "200.00")
        self.assertEqual(row["delta_actual"], "150.00")
        self.assertEqual(row["delta_pct"], "75.00")
        self.assertEqual(payload["compare_period"]["months"], [1, 2, 3])
        self.assertEqual(payload["totals"]["expense"]["prior_actual"], "200.00")

    def test_compare_keeps_accounts_that_only_moved_in_prior_period(self):
        self._spend(self.other, "120", 1)
        self._spend(self.expense, "350", 4)

        payload = budget_vs_actual(self.company, self.fy, quarter=2, compare={"quarter": 1})
        rows = {row["account_code"]: row for row in payload["rows"]}

        self.assertIn("6100", rows)
        prior_only = rows["6100"]
        self.assertTrue(prior_only["only_in_prior"])
        self.assertEqual(prior_only["actual"], "0.00")
        self.assertEqual(prior_only["prior_actual"], "120.00")

    def test_view_accepts_quarter_and_compare(self):
        self._spend(self.expense, "50", 1)
        self._spend(self.expense, "350", 4)

        resp = self.client.get(
            REPORT_URL, {"fiscal_year": self.fy.pk, "quarter": 2, "compare_quarter": 1}, format="json"
        )

        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["period"]["months"], [4, 5, 6])
        row = {row["account_code"]: row for row in resp.data["rows"]}["6000"]
        self.assertEqual(row["prior_actual"], "50.00")

    def test_view_rejects_bad_periods(self):
        resp = self.client.get(REPORT_URL, {"fiscal_year": self.fy.pk, "month_from": 6, "month_to": 2}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

        resp = self.client.get(REPORT_URL, {"fiscal_year": self.fy.pk, "quarter": 2, "month": 3}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)


class OpeningEntryBranchIdentityTests(TestCase):
    """بند ١٧٦ — سيناريو ١٢٬٠٠٠: افتتاحي على حساب مصروف وهوية الفروع."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.fy = create_fiscal_year(self.company, 2026)
        self.expense = get_account(self.company, "6000")
        self.cash = get_account(self.company, "1000")
        BudgetLine.objects.create(
            company=self.company,
            fiscal_year=self.fy,
            account=self.expense,
            month=1,
            amount=Decimal("10000"),
        )
        # قيد افتتاحي ١٢٬٠٠٠ على حساب مصروف، بلا فرع.
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 1, 1),
            description="رصيد افتتاحي",
            lines=[
                {"account": self.expense, "debit": Decimal("12000"), "credit": Decimal("0")},
                {"account": self.cash, "debit": Decimal("0"), "credit": Decimal("12000")},
            ],
            source_type="opening",
            confirm_negative_treasury=True,
            confirm_budget_overrun=True,
        )
        # مصروف فعلي على الفرع الرئيسي ٣٬٠٠٠.
        post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=datetime.date(2026, 1, 15),
            description="مصروف فرع",
            lines=[
                {"account": self.expense, "debit": Decimal("3000"), "credit": Decimal("0")},
                {"account": self.cash, "debit": Decimal("0"), "credit": Decimal("3000")},
            ],
            confirm_negative_treasury=True,
            confirm_budget_overrun=True,
        )

    def _report(self, branch=None):
        return budget_vs_actual(self.company, self.fy, up_to_month=1, branch=branch)

    def _actual(self, branch=None):
        rows = {row["account_code"]: row for row in self._report(branch)["rows"]}
        return Decimal(rows["6000"]["actual"])

    def test_opening_entry_is_not_actual_movement(self):
        self.assertEqual(self._actual(None), Decimal("3000.00"))

    def test_opening_entry_does_not_leak_into_unbranched(self):
        rows = {row["account_code"]: row for row in self._report(None)["rows"]}
        self.assertEqual(Decimal(rows["6000"]["unbranched"]), Decimal("0.00"))
        self.assertEqual(Decimal(self._report(None)["unbranched_totals"]["expense"]["actual"]), Decimal("0.00"))

    def test_branch_plus_unbranched_equals_company_total(self):
        total = self._actual(None)
        branch = self._actual(self.branch)
        unbranched = Decimal(self._report(None)["unbranched_totals"]["expense"]["actual"])

        self.assertEqual(branch, Decimal("3000.00"))
        self.assertEqual(branch + unbranched, total)

    def test_opening_entry_does_not_create_a_false_overrun(self):
        rows = {row["account_code"]: row for row in self._report(None)["rows"]}
        self.assertFalse(rows["6000"]["overrun"])
        self.assertEqual(rows["6000"]["budgeted"], "10000.00")
