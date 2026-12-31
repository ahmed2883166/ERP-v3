"""اختبارات موازنات الشركة: الشبكة، ومخطط مقابل فعلي، وعلامة التجاوز."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, post_journal, seed_default_chart
from budgets.services import budget_vs_actual
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles


def make_company():
    company = create_company_with_setup(name=unique_company_name())
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="admin",
        password="pass1234",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class BudgetTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        today = datetime.date.today()
        self.fy = create_fiscal_year(self.company, today.year)
        self.expense = get_account(self.company, "6000")
        self.revenue = get_account(self.company, "4000")
        self.cash = get_account(self.company, "1000")

    def _save_grid(self, lines):
        resp = self.client.post(
            "/api/budgets/lines/save-grid/",
            {
                "fiscal_year": self.fy.pk,
                "lines": lines,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def test_save_grid_and_report(self):
        self._save_grid(
            [
                {"account": "6000", "month": 1, "amount": "1000"},
                {"account": "6000", "month": 2, "amount": "1000"},
                {"account": "4000", "month": 1, "amount": "5000"},
            ]
        )
        # مصروف فعلي 1500 في يناير (يتجاوز مخطط 1000).
        post_journal(
            company=self.company,
            entry_date=datetime.date(self.fy.start_date.year, 1, 15),
            description="مصروف يناير",
            lines=[
                {"account": self.expense, "debit": Decimal("1500"), "credit": Decimal("0")},
                {"account": self.cash, "debit": Decimal("0"), "credit": Decimal("1500")},
            ],
            confirm_negative_treasury=True,
            confirm_budget_overrun=True,
        )
        report = budget_vs_actual(self.company, self.fy, up_to_month=2)
        rows = {r["account_code"]: r for r in report["rows"]}
        self.assertEqual(rows["6000"]["budgeted"], "2000.00")
        self.assertEqual(rows["6000"]["actual"], "1500.00")
        self.assertEqual(rows["6000"]["variance"], "-500.00")
        self.assertEqual(rows["6000"]["variance_pct"], "-25.00")
        self.assertFalse(rows["6000"]["overrun"])
        self.assertEqual(rows["4000"]["budgeted"], "5000.00")
        self.assertEqual(rows["4000"]["actual"], "0.00")
        # إيراد دون المخطط = تقصير يُعلَّم، لكنه ليس «تجاوزًا» (BG-06).
        self.assertFalse(rows["4000"]["overrun"])
        self.assertTrue(rows["4000"]["unfavorable"])
        # الإجماليات منفصلة: مصروفات، إيرادات، صافي — لا جمع بينهما (BG-01).
        self.assertEqual(report["totals"]["expense"]["budgeted"], "2000.00")
        self.assertEqual(report["totals"]["revenue"]["budgeted"], "5000.00")
        self.assertEqual(report["totals"]["net"]["budgeted"], "3000.00")

    def test_overrun_flagged_when_expense_exceeds(self):
        self._save_grid([{"account": "6000", "month": 1, "amount": "100"}])
        post_journal(
            company=self.company,
            entry_date=datetime.date(self.fy.start_date.year, 1, 10),
            description="مصروف زائد",
            lines=[
                {"account": self.expense, "debit": Decimal("250"), "credit": Decimal("0")},
                {"account": self.cash, "debit": Decimal("0"), "credit": Decimal("250")},
            ],
            confirm_negative_treasury=True,
            confirm_budget_overrun=True,
        )
        report = budget_vs_actual(self.company, self.fy, up_to_month=1)
        row = report["rows"][0]
        self.assertTrue(row["overrun"])
        self.assertEqual(row["variance_pct"], "150.00")

    def test_zero_amount_freezes_line(self):
        # قرار ٢٠ ديسمبر ٢٠٢٦: صفر سطر حقيقي يقفل الصرف، لا يحذف السطر —
        # «ممنوع الصرف» لا يُعبَّر عنه بحذف سقف. الحذف بزر الحذف وحده.
        self._save_grid([{"account": "6000", "month": 1, "amount": "100"}])
        resp = self._save_grid([{"account": "6000", "month": 1, "amount": "0"}])
        self.assertEqual(resp["saved"], 1)
        self.assertEqual(resp["frozen"], 1)
        self.assertEqual(resp["deleted"], 0)
        report = budget_vs_actual(self.company, self.fy)
        self.assertEqual(len(report["rows"]), 1)
        self.assertEqual(report["rows"][0]["budgeted"], "0.00")
        self.assertTrue(report["rows"][0]["has_budget"])

    def test_budget_never_blocks_posting(self):
        # تجاوز الموازنة لا يمنع نهائيًا — تأكيد صريح ثم يرحّل.
        self._save_grid([{"account": "6000", "month": 1, "amount": "1"}])
        entry = post_journal(
            company=self.company,
            entry_date=datetime.date(self.fy.start_date.year, 1, 10),
            description="مصروف أكبر من الموازنة بكثير",
            lines=[
                {"account": self.expense, "debit": Decimal("99999"), "credit": Decimal("0")},
                {"account": self.cash, "debit": Decimal("0"), "credit": Decimal("99999")},
            ],
            confirm_negative_treasury=True,
            confirm_budget_overrun=True,
        )
        self.assertIsNotNone(entry.pk)

    def test_report_endpoint(self):
        self._save_grid([{"account": "6000", "month": 1, "amount": "100"}])
        resp = self.client.get("/api/budgets/report/", {"fiscal_year": self.fy.pk})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["fiscal_year"], self.fy.name)
        self.assertEqual(len(resp.data["rows"]), 1)

    def test_invalid_row_rejects_whole_grid_no_partial_save(self):
        from budgets.models import BudgetLine

        self._save_grid([{"account": "6000", "month": 1, "amount": "100"}])
        for bad in (
            {"account": "9999", "month": 2, "amount": "50"},
            {"account": "4000", "month": 13, "amount": "50"},
            {"account": "4000", "month": 2, "amount": "-50"},
            {"account": "4000", "month": 2, "amount": "abc"},
            {"account": "4000", "month": 2},
        ):
            resp = self.client.post(
                "/api/budgets/lines/save-grid/",
                {
                    "fiscal_year": self.fy.pk,
                    # صف صحيح (تعديل) + حذف + صف غير صحيح: لا شيء يُطبَّق.
                    "lines": [
                        {"account": "6000", "month": 1, "amount": "777"},
                        {"account": "6000", "month": 3, "amount": "0"},
                        bad,
                    ],
                },
                format="json",
            )
            self.assertEqual(resp.status_code, 400, resp.content)
            self.assertIn("لم يُحفظ أي صف", resp.data["detail"])
            line = BudgetLine.objects.get(company=self.company, fiscal_year=self.fy, account=self.expense, month=1)
            self.assertEqual(line.amount, Decimal("100"))
            self.assertEqual(BudgetLine.objects.filter(company=self.company, fiscal_year=self.fy).count(), 1)

    def test_closing_entry_excluded_from_actuals(self):
        self._save_grid([{"account": "6000", "month": 1, "amount": "1000"}])
        post_journal(
            company=self.company,
            entry_date=datetime.date(self.fy.start_date.year, 1, 15),
            description="مصروف",
            lines=[
                {"account": self.expense, "debit": Decimal("1500"), "credit": Decimal("0")},
                {"account": self.cash, "debit": Decimal("0"), "credit": Decimal("1500")},
            ],
            confirm_negative_treasury=True,
            confirm_budget_overrun=True,
        )
        # قيد إقفال يصفّر المصروف إلى الأرباح المحتجزة.
        post_journal(
            company=self.company,
            entry_date=self.fy.end_date,
            description="إقفال السنة",
            lines=[
                {"account": "3200", "debit": Decimal("1500"), "credit": Decimal("0")},
                {"account": self.expense, "debit": Decimal("0"), "credit": Decimal("1500")},
            ],
            source_type="closing",
        )
        report = budget_vs_actual(self.company, self.fy)
        row = report["rows"][0]
        self.assertEqual(row["actual"], "1500.00")
        self.assertTrue(row["overrun"])

    def test_zero_budget_variance_pct_null(self):
        from budgets.models import BudgetLine

        BudgetLine.objects.create(
            company=self.company, fiscal_year=self.fy, account=self.expense, month=1, amount=Decimal("0")
        )
        report = budget_vs_actual(self.company, self.fy)
        row = report["rows"][0]
        self.assertEqual(row["budgeted"], "0.00")
        self.assertIsNone(row["variance_pct"])
