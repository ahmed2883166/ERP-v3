"""دفعة ١ (٢٠ ديسمبر ٢٠٢٦) — م-1 اعتماد/قفل الموازنة وم-6/ن-1 تقرير الفرع.

م-1: الاعتماد يلقط نسخة مرقمة مقفلة تحكم الحارس والتقرير؛ التعديل بعدها
بمراجعة مفتوحة بسبب، والنسخة المعتمدة تبقى حاكمة حتى اعتماد المراجعة —
فرفع سطر بعد تجاوز لا يمحو التجاوز.
م-6/ن-1: تقرير فرع يقارن سطور الفرع نفسه، وسطر الشركة سقف لا يُقارَن،
وسطور فروع أخرى لا تظهر.
ن-2: الافتتاحي لا يدخل فعلي حارس المصروف.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import BudgetOverrunConfirmationRequired, get_account, post_journal
from budgets.models import BudgetApprovedLine, BudgetLine, BudgetPlan
from budgets.services import budget_vs_actual
from budgets.tests import make_company
from core.services import create_fiscal_year

GRID_URL = "/api/budgets/lines/save-grid/"
APPROVE_URL = "/api/budgets/plan/approve/"
REVISE_URL = "/api/budgets/plan/revise/"
PLAN_URL = "/api/budgets/plan/"


class BudgetApprovalLockTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.fy = create_fiscal_year(self.company, 2026)
        self.expense = get_account(self.company, "6000")
        self.cash = get_account(self.company, "1000")
        self.line = BudgetLine.objects.create(
            company=self.company, fiscal_year=self.fy, account=self.expense, month=12, amount=Decimal("100000")
        )

    def _spend(self, amount, month=12, confirm=True):
        return post_journal(
            company=self.company,
            branch=self.branch,
            entry_date=datetime.date(2026, month, 15),
            description="مصروف",
            lines=[
                {"account": self.expense, "debit": Decimal(amount), "credit": Decimal("0")},
                {"account": self.cash, "debit": Decimal("0"), "credit": Decimal(amount)},
            ],
            confirm_negative_treasury=True,
            confirm_budget_overrun=confirm,
        )

    def _approve(self):
        resp = self.client.post(APPROVE_URL, {"fiscal_year": self.fy.pk}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp

    def test_approval_locks_grid_api_and_delete(self):
        resp = self._approve()
        self.assertEqual(resp.data["status"], "approved")
        self.assertEqual(resp.data["approved_version"], 1)
        self.assertTrue(resp.data["locked"])

        grid = self.client.post(
            GRID_URL,
            {"fiscal_year": self.fy.pk, "lines": [{"account": self.expense.pk, "month": 12, "amount": "160000"}]},
            format="json",
        )
        self.assertEqual(grid.status_code, 400, grid.content)
        patch = self.client.patch(f"/api/budgets/lines/{self.line.pk}/", {"amount": "160000"}, format="json")
        self.assertEqual(patch.status_code, 400, patch.content)
        delete = self.client.delete(f"/api/budgets/lines/{self.line.pk}/")
        self.assertEqual(delete.status_code, 400, delete.content)
        self.line.refresh_from_db()
        self.assertEqual(self.line.amount, Decimal("100000"))

    def test_raising_draft_during_revision_does_not_erase_overrun(self):
        """سيناريو م-1 الأصلي: تجاوز ١٥٠٬٠٠٠ على ١٠٠٬٠٠٠ لا يختفي برفع السطر."""
        self._approve()
        self._spend("150000")

        # فتح مراجعة بلا سبب مرفوض.
        no_reason = self.client.post(REVISE_URL, {"fiscal_year": self.fy.pk, "reason": ""}, format="json")
        self.assertEqual(no_reason.status_code, 400, no_reason.content)
        revise = self.client.post(
            REVISE_URL, {"fiscal_year": self.fy.pk, "reason": "زيادة أسعار معتمدة"}, format="json"
        )
        self.assertEqual(revise.status_code, 200, revise.content)
        self.assertEqual(revise.data["status"], "revising")

        # رفع المسودة إلى ١٦٠٬٠٠٠ مسموح أثناء المراجعة...
        grid = self.client.post(
            GRID_URL,
            {
                "fiscal_year": self.fy.pk,
                "lines": [
                    {
                        "account": self.expense.pk,
                        "month": 12,
                        "amount": "160000",
                        "reason": "زيادة أسعار معتمدة",
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(grid.status_code, 200, grid.content)

        # ...لكن التقرير ما زال على النسخة المعتمدة ١: تجاوز ظاهر.
        report = budget_vs_actual(self.company, self.fy)
        row = next(r for r in report["rows"] if r["account_code"] == "6000")
        self.assertEqual(row["budgeted"], "100000.00")
        self.assertEqual(row["actual"], "150000.00")
        self.assertTrue(row["overrun"])
        self.assertEqual(report["budget_plan"]["approved_version"], 1)
        self.assertEqual(report["budget_plan"]["governing"], "approved_snapshot")

        # والحارس ما زال على ١٠٠٬٠٠٠: صرف جديد يحذّر بالسقف المعتمد.
        with self.assertRaises(BudgetOverrunConfirmationRequired) as ctx:
            self._spend("1000", confirm=False)
        self.assertEqual(ctx.exception.warnings[0]["budget_amount"], Decimal("100000.00"))

        # اعتماد المراجعة ينتج النسخة ٢ ويحكم من لحظته، والنسخة ١ محفوظة.
        resp = self._approve()
        self.assertEqual(resp.data["approved_version"], 2)
        report = budget_vs_actual(self.company, self.fy)
        row = next(r for r in report["rows"] if r["account_code"] == "6000")
        self.assertEqual(row["budgeted"], "160000.00")
        self.assertFalse(row["overrun"])
        versions = sorted(BudgetApprovedLine.objects.filter(company=self.company).values_list("version", "amount"))
        self.assertEqual(versions, [(1, Decimal("100000")), (2, Decimal("160000"))])
        plan = BudgetPlan.objects.get(company=self.company, fiscal_year=self.fy)
        self.assertEqual(plan.status, BudgetPlan.Status.APPROVED)

    def test_plan_endpoint_reports_draft_before_approval(self):
        resp = self.client.get(PLAN_URL, {"fiscal_year": self.fy.pk})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "draft")
        self.assertEqual(resp.data["approved_version"], 0)
        self.assertFalse(resp.data["locked"])

    def test_double_approval_without_revision_is_rejected(self):
        self._approve()
        resp = self.client.post(APPROVE_URL, {"fiscal_year": self.fy.pk}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)


class BranchBudgetReportTests(TestCase):
    def setUp(self):
        self.company, self.branch_a, self.user = make_company()
        self.branch_b = self.company.branches.create(name="فرع ب")
        self.fy = create_fiscal_year(self.company, 2026)
        self.expense = get_account(self.company, "6000")
        self.cash = get_account(self.company, "1000")

    def _line(self, amount, branch=None):
        return BudgetLine.objects.create(
            company=self.company,
            fiscal_year=self.fy,
            account=self.expense,
            month=1,
            amount=Decimal(amount),
            branch=branch,
        )

    def _spend(self, amount, branch):
        return post_journal(
            company=self.company,
            branch=branch,
            entry_date=datetime.date(2026, 1, 15),
            description="مصروف",
            lines=[
                {"account": self.expense, "debit": Decimal(amount), "credit": Decimal("0")},
                {"account": self.cash, "debit": Decimal("0"), "credit": Decimal(amount)},
            ],
            confirm_negative_treasury=True,
            confirm_budget_overrun=True,
        )

    def test_branch_report_compares_branch_lines_only(self):
        """سيناريو ن-1: شركة ١٠٠٬٠٠٠ وفرع أ ٣٠٬٠٠٠ وفرع ب ٤٠٬٠٠٠."""
        self._line("100000")
        self._line("30000", branch=self.branch_a)
        self._line("40000", branch=self.branch_b)
        self._spend("35000", self.branch_a)
        self._spend("10000", self.branch_b)

        report = budget_vs_actual(self.company, self.fy, branch=self.branch_a)
        rows = [r for r in report["rows"] if r["account_code"] == "6000"]
        by_scope = {r["scope"]: r for r in rows}
        # سطر فرع ب لا يظهر في تقرير فرع أ.
        self.assertEqual(sorted(by_scope), ["branch", "company"])
        branch_row = by_scope["branch"]
        self.assertEqual(branch_row["budgeted"], "30000.00")
        self.assertEqual(branch_row["actual"], "35000.00")
        self.assertEqual(branch_row["variance"], "5000.00")
        self.assertTrue(branch_row["overrun"])
        self.assertTrue(branch_row["comparable"])
        # سطر الشركة سقف أعلى: يُعرض ولا يُقارَن بفعلي فرع واحد.
        cap_row = by_scope["company"]
        self.assertTrue(cap_row["cap_only"])
        self.assertIsNone(cap_row["variance"])
        self.assertFalse(cap_row["comparable"])
        # الإجماليات على مخطط الفرع وفعليه.
        self.assertEqual(report["totals"]["expense"]["budgeted"], "30000.00")
        self.assertEqual(report["totals"]["expense"]["actual"], "35000.00")
        self.assertEqual(report["totals"]["expense"]["variance"], "5000.00")
        self.assertTrue(report["comparable"])
        self.assertEqual(report["budget_scope"], "branch")

    def test_branch_report_without_branch_lines_stays_incomparable(self):
        self._line("100000")
        self._spend("35000", self.branch_a)

        report = budget_vs_actual(self.company, self.fy, branch=self.branch_a)
        row = next(r for r in report["rows"] if r["account_code"] == "6000")
        self.assertIsNone(row["variance"])
        self.assertFalse(report["comparable"])
        self.assertEqual(report["budget_scope"], "company")
        self.assertIsNone(report["totals"]["expense"]["variance"])


class OpeningEntryGuardTests(TestCase):
    def test_opening_entry_does_not_trigger_budget_guard(self):
        """ن-2: افتتاحي مصروف ١٢٬٠٠٠ وموازنة ١٠٬٠٠٠ وصرف ١٬٠٠٠ بلا تحذير."""
        company, branch, _user = make_company()
        fy = create_fiscal_year(company, 2026)
        expense = get_account(company, "6000")
        cash = get_account(company, "1000")
        BudgetLine.objects.create(company=company, fiscal_year=fy, account=expense, month=1, amount=Decimal("10000"))
        post_journal(
            company=company,
            branch=branch,
            entry_date=datetime.date(2026, 1, 1),
            description="افتتاحي",
            lines=[
                {"account": expense, "debit": Decimal("12000"), "credit": Decimal("0")},
                {"account": cash, "debit": Decimal("0"), "credit": Decimal("12000")},
            ],
            source_type="opening",
            source_id="opening-guard",
            confirm_negative_treasury=True,
            confirm_budget_overrun=True,
        )
        # صرف حقيقي ١٬٠٠٠ داخل الموازنة: لا تأكيد مطلوب.
        post_journal(
            company=company,
            branch=branch,
            entry_date=datetime.date(2026, 1, 15),
            description="مصروف",
            lines=[
                {"account": expense, "debit": Decimal("1000"), "credit": Decimal("0")},
                {"account": cash, "debit": Decimal("0"), "credit": Decimal("1000")},
            ],
            confirm_negative_treasury=True,
            confirm_budget_overrun=False,
        )
