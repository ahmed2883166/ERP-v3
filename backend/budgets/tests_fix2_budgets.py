"""دفعة ٢ — موازنات: ن-2/ن-3/ن-4، م-10/م-12/م-13/م-16/م-17."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import ChartOfAccount
from accounting.services import BudgetOverrunConfirmationRequired, get_account, post_journal
from budgets.models import BudgetLine, BudgetLineRevision
from budgets.services import budget_month_actual, budget_vs_actual
from budgets.tests import make_company
from core.models import FiscalYear
from core.services import create_fiscal_year

D = Decimal


class Fix2BudgetsTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.fy = create_fiscal_year(self.company, 2026)
        self.expense = get_account(self.company, "6000")
        self.cash = get_account(self.company, "1000")

    def _post_expense(self, amount, day, source_type="manual", confirm=True):
        return post_journal(
            company=self.company,
            entry_date=day,
            description="مصروف اختبار",
            lines=[
                {"account": self.expense, "debit": D(amount), "credit": D("0")},
                {"account": self.cash, "debit": D("0"), "credit": D(amount)},
            ],
            source_type=source_type,
            confirm_negative_treasury=True,
            confirm_budget_overrun=confirm,
        )

    def test_guard_and_month_actual_exclude_opening(self):
        BudgetLine.objects.create(
            company=self.company, fiscal_year=self.fy, account=self.expense, month=1, amount=D("10000")
        )
        self._post_expense("12000", datetime.date(2026, 1, 1), source_type="opening")
        # صرف فعلي 1,000 داخل السقف: لا تحذير وهمي 13,000 (ن-2).
        self._post_expense("1000", datetime.date(2026, 1, 15), confirm=False)
        self.assertEqual(budget_month_actual(self.company, self.fy, 1, self.expense), D("1000.00"))
        with self.assertRaises(BudgetOverrunConfirmationRequired):
            self._post_expense("9500", datetime.date(2026, 1, 20), confirm=False)

    def test_fiscal_month_clipped_at_start_date(self):
        fy = FiscalYear.objects.create(
            company=self.company,
            name="2026-27",
            start_date=datetime.date(2026, 7, 15),
            end_date=datetime.date(2027, 7, 14),
        )
        BudgetLine.objects.create(
            company=self.company, fiscal_year=fy, account=self.expense, month=1, amount=D("10000")
        )
        self._post_expense("9000", datetime.date(2026, 7, 10))  # قبل بداية السنة
        self._post_expense("1000", datetime.date(2026, 7, 20))
        report = budget_vs_actual(self.company, fy, month_from=1, month_to=1)
        row = next(r for r in report["rows"] if r["account_code"] == "6000")
        self.assertEqual(report["date_from"], "2026-07-15")
        self.assertEqual(row["actual"], "1000.00")
        self.assertEqual(budget_month_actual(self.company, fy, 1, self.expense), D("1000.00"))

    def test_notes_and_revision_scope(self):
        branch_b = self.company.branches.create(name="فرع ب")
        BudgetLine.objects.create(
            company=self.company, fiscal_year=self.fy, account=self.expense, month=1, amount=D("100000")
        )
        BudgetLine.objects.create(
            company=self.company,
            fiscal_year=self.fy,
            account=self.expense,
            month=1,
            amount=D("30000"),
            branch=self.branch,
        )
        BudgetLine.objects.create(
            company=self.company, fiscal_year=self.fy, account=self.expense, month=1, amount=D("40000"), branch=branch_b
        )
        BudgetLineRevision.objects.create(
            company=self.company,
            fiscal_year=self.fy,
            account=self.expense,
            month=1,
            branch=self.branch,
            old_amount=D("25000"),
            new_amount=D("30000"),
            reason="تعديل فرع أ",
        )
        report = budget_vs_actual(self.company, self.fy, month_from=1, month_to=1)
        self.assertIn("الرصيد الختامي", report["balance_sheet_actual_note_ar"])
        self.assertIn("ليس صافي ربح الشركة الكلي", report["net_note_ar"])
        by_branch = {r.get("branch"): r for r in report["rows"] if r["account_code"] == "6000"}
        self.assertEqual(by_branch[self.branch.pk].get("revision_count"), 1)
        self.assertNotIn("revision_count", by_branch[None])
        self.assertNotIn("revision_count", by_branch[branch_b.pk])

    def test_negative_budget_contra_only(self):
        contra = ChartOfAccount.objects.create(
            company=self.company, code="6050", name_ar="خصومات مخططة", kind=ChartOfAccount.Kind.EXPENSE
        )
        resp = self.client.post(
            "/api/budgets/lines/save-grid/",
            {"fiscal_year": self.fy.pk, "lines": [{"account": "6050", "month": 1, "amount": "-20000"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(BudgetLine.objects.get(account=contra).amount, D("-20000.00"))
        resp = self.client.post(
            "/api/budgets/lines/save-grid/",
            {"fiscal_year": self.fy.pk, "lines": [{"account": "6000", "month": 1, "amount": "-100"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        resp = self.client.post(
            "/api/budgets/lines/",
            {"fiscal_year": self.fy.pk, "account": self.expense.pk, "month": 2, "amount": "-100.00"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_copy_year_and_distribute_annual(self):
        fy27 = create_fiscal_year(self.company, 2027)
        BudgetLine.objects.create(
            company=self.company, fiscal_year=self.fy, account=self.expense, month=1, amount=D("10000")
        )
        BudgetLine.objects.create(
            company=self.company, fiscal_year=fy27, account=self.expense, month=1, amount=D("5000")
        )
        resp = self.client.post(
            "/api/budgets/lines/copy-year/",
            {"from_fiscal_year": self.fy.pk, "to_fiscal_year": fy27.pk, "growth_pct": "10"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["skipped"], 1)
        resp = self.client.post(
            "/api/budgets/lines/copy-year/",
            {"from_fiscal_year": self.fy.pk, "to_fiscal_year": fy27.pk, "growth_pct": "10", "overwrite": True},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(BudgetLine.objects.get(fiscal_year=fy27, account=self.expense, month=1).amount, D("11000.00"))
        resp = self.client.post(
            "/api/budgets/lines/distribute-annual/",
            {"fiscal_year": fy27.pk, "account": "6100", "annual_amount": "100000"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        amounts = list(
            BudgetLine.objects.filter(fiscal_year=fy27, account__code="6100")
            .order_by("month")
            .values_list("amount", flat=True)
        )
        self.assertEqual(len(amounts), 12)
        self.assertEqual(sum(amounts), D("100000.00"))
        self.assertEqual(amounts[-1], D("8333.37"))

    def test_compare_prior_fiscal_year(self):
        fy25 = create_fiscal_year(self.company, 2025)
        BudgetLine.objects.create(
            company=self.company, fiscal_year=fy25, account=self.expense, month=1, amount=D("8000")
        )
        BudgetLine.objects.create(
            company=self.company, fiscal_year=self.fy, account=self.expense, month=1, amount=D("10000")
        )
        self._post_expense("9000", datetime.date(2026, 1, 15))
        resp = self.client.get(
            f"/api/budgets/report/?company={self.company.pk}&fiscal_year={self.fy.pk}"
            f"&month_from=1&month_to=1&compare_fiscal_year={fy25.pk}"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        row = next(r for r in resp.data["rows"] if r["account_code"] == "6000")
        self.assertEqual(row["prior_budgeted"], "8000.00")
        self.assertEqual(resp.data["compare_fiscal_year"], fy25.name)
