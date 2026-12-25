"""الدفعة الثانية (٢٠ ديسمبر ٢٠٢٦) — بند ١٦٢ (موازنة صفرية) وبند ١٥٩ (نسخ التعديل).

١٦٢ «موازنة صفرية: تجميد مستحيل» — كان المبلغ صفر في الشبكة **يحذف** السطر،
     فمستحيل أن تقول «ممنوع الصرف على الحساب هذا الشهر»؛ والحذف يعني «لا
     سقف». القرار (٢٠ ديسمبر ٢٠٢٦): صفر سطر حقيقي يقفل الصرف، والحذف بزر
     الحذف على شاشة السطر.

١٥٩ «موازنة بلا اعتماد/قفل/نسخ تُعدَّل رجعيًا فيختفي تجاوز» — لا قفل يمنع
     التعديل، لكن كل تعديل يُحفظ كنسخة (قديم ← جديد + الفاعل + الوقت +
     السبب)، والتقرير يبيّن أن سطر الشهر عُدّل بعد وجود صرف فعلي. وتعديل سطر
     شهر عليه تجاوز قائم يحتاج سببًا مكتوبًا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import BudgetOverrunConfirmationRequired, get_account, post_journal
from budgets.models import BudgetLine, BudgetLineRevision
from budgets.services import budget_vs_actual
from budgets.tests import make_company
from core.services import create_fiscal_year

GRID_URL = "/api/budgets/lines/save-grid/"
LINES_URL = "/api/budgets/lines/"


class ZeroBudgetFreezeTests(TestCase):
    """بند ١٦٢ — صفر يقفل الصرف ولا يحذف السطر."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.fy = create_fiscal_year(self.company, 2026)
        self.expense = get_account(self.company, "6000")
        self.cash = get_account(self.company, "1000")

    def _grid(self, lines):
        resp = self.client.post(GRID_URL, {"fiscal_year": self.fy.pk, "lines": lines}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def _spend(self, amount, confirm=False):
        return post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 1, 15),
            description="مصروف",
            lines=[
                {"account": self.expense, "debit": Decimal(amount), "credit": Decimal("0")},
                {"account": self.cash, "debit": Decimal("0"), "credit": Decimal(amount)},
            ],
            confirm_negative_treasury=True,
            confirm_budget_overrun=confirm,
        )

    def test_zero_budget_line_freezes_spending(self):
        self._grid([{"account": self.expense.pk, "month": 1, "amount": "0"}])

        line = BudgetLine.objects.get(company=self.company, account=self.expense, month=1)
        self.assertEqual(line.amount, Decimal("0.00"))

        with self.assertRaises(BudgetOverrunConfirmationRequired) as ctx:
            self._spend("10")

        warning = ctx.exception.warnings[0]
        self.assertEqual(warning["budget_amount"], Decimal("0.00"))
        self.assertEqual(warning["actual_after"], Decimal("10.00"))

    def test_zero_budget_line_shows_in_report_as_overrun(self):
        self._grid([{"account": self.expense.pk, "month": 1, "amount": "0"}])
        self._spend("10", confirm=True)

        report = budget_vs_actual(self.company, self.fy)
        row = {row["account_code"]: row for row in report["rows"]}["6000"]

        self.assertTrue(row["has_budget"])
        self.assertEqual(row["budgeted"], "0.00")
        self.assertEqual(row["actual"], "10.00")
        self.assertTrue(row["overrun"])

    def test_deleting_the_line_lifts_the_freeze(self):
        self._grid([{"account": self.expense.pk, "month": 1, "amount": "0"}])
        line = BudgetLine.objects.get(company=self.company, account=self.expense, month=1)

        resp = self.client.delete(f"{LINES_URL}{line.pk}/")
        self.assertEqual(resp.status_code, 204, resp.content)

        self.assertFalse(BudgetLine.objects.filter(company=self.company, account=self.expense).exists())
        self._spend("10")  # بلا سطر: لا سقف أصلًا فلا تحذير


class BudgetRevisionTests(TestCase):
    """بند ١٥٩ — كل تعديل موازنة يترك نسخة، والتقرير يبيّن التعديل الرجعي."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.fy = create_fiscal_year(self.company, 2026)
        self.expense = get_account(self.company, "6000")
        self.cash = get_account(self.company, "1000")

    def _grid(self, lines, expect=200):
        resp = self.client.post(GRID_URL, {"fiscal_year": self.fy.pk, "lines": lines}, format="json")
        self.assertEqual(resp.status_code, expect, resp.content)
        return resp.data

    def _spend(self, amount, confirm=False):
        return post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 1, 15),
            description="مصروف",
            lines=[
                {"account": self.expense, "debit": Decimal(amount), "credit": Decimal("0")},
                {"account": self.cash, "debit": Decimal("0"), "credit": Decimal(amount)},
            ],
            confirm_negative_treasury=True,
            confirm_budget_overrun=confirm,
        )

    def test_grid_update_records_revision_with_actor_and_reason(self):
        self._grid([{"account": self.expense.pk, "month": 1, "amount": "100"}])
        self._grid([{"account": self.expense.pk, "month": 1, "amount": "150", "reason": "إعادة تقدير"}])

        revisions = BudgetLineRevision.objects.filter(company=self.company, month=1).order_by("changed_at")
        self.assertEqual(revisions.count(), 2)

        created = revisions[0]
        self.assertIsNone(created.old_amount)
        self.assertEqual(created.new_amount, Decimal("100.00"))
        self.assertEqual(created.source, BudgetLineRevision.Source.GRID)
        self.assertEqual(created.changed_by_id, self.user.pk)

        updated = revisions[1]
        self.assertEqual(updated.old_amount, Decimal("100.00"))
        self.assertEqual(updated.new_amount, Decimal("150.00"))
        self.assertEqual(updated.reason, "إعادة تقدير")
        self.assertEqual(updated.changed_by_id, self.user.pk)

    def test_api_update_and_delete_record_revisions(self):
        self._grid([{"account": self.expense.pk, "month": 2, "amount": "100"}])
        line = BudgetLine.objects.get(company=self.company, month=2)

        resp = self.client.patch(f"{LINES_URL}{line.pk}/", {"amount": "120"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

        resp = self.client.delete(f"{LINES_URL}{line.pk}/")
        self.assertEqual(resp.status_code, 204, resp.content)

        revisions = BudgetLineRevision.objects.filter(company=self.company, month=2).order_by("changed_at")
        self.assertEqual(
            [(r.old_amount, r.new_amount) for r in revisions],
            [(None, Decimal("100.00")), (Decimal("100.00"), Decimal("120.00")), (Decimal("120.00"), None)],
        )
        self.assertEqual(revisions.last().source, BudgetLineRevision.Source.API)

    def test_reason_required_when_month_already_over_budget(self):
        self._grid([{"account": self.expense.pk, "month": 1, "amount": "100"}])
        self._spend("150", confirm=True)

        # بلا سبب: مرفوض — وإلا رُفع السقف بعد الصرف فاختفى التجاوز.
        data = self._grid([{"account": self.expense.pk, "month": 1, "amount": "200"}], expect=400)
        self.assertIn("سبب", data["detail"])
        self.assertEqual(BudgetLine.objects.get(company=self.company, month=1).amount, Decimal("100.00"))

        # بسبب مكتوب: يمرّ، والنسخة تحمل السبب.
        self._grid([{"account": self.expense.pk, "month": 1, "amount": "200", "reason": "اعتماد موازنة إضافية"}])
        self.assertEqual(BudgetLine.objects.get(company=self.company, month=1).amount, Decimal("200.00"))
        revision = BudgetLineRevision.objects.filter(company=self.company, month=1).order_by("changed_at").last()
        self.assertEqual(revision.reason, "اعتماد موازنة إضافية")

    def test_reason_not_required_without_overrun(self):
        self._grid([{"account": self.expense.pk, "month": 1, "amount": "100"}])
        self._spend("40")

        self._grid([{"account": self.expense.pk, "month": 1, "amount": "120"}])
        self.assertEqual(BudgetLine.objects.get(company=self.company, month=1).amount, Decimal("120.00"))

    def test_report_flags_budget_revised_after_posting(self):
        self._grid([{"account": self.expense.pk, "month": 1, "amount": "100"}])
        self._spend("150", confirm=True)
        self._grid([{"account": self.expense.pk, "month": 1, "amount": "300", "reason": "إعادة تقدير"}])

        report = budget_vs_actual(self.company, self.fy)
        row = {row["account_code"]: row for row in report["rows"]}["6000"]

        self.assertEqual(row["budgeted"], "300.00")
        self.assertEqual(row["revision_count"], 1)
        self.assertTrue(row["revised_after_posting"])
        self.assertIn("بعد وجود صرف فعلي", row["revision_note_ar"])

    def test_report_without_revisions_has_no_flags(self):
        self._grid([{"account": self.expense.pk, "month": 1, "amount": "100"}])
        self._spend("40")

        report = budget_vs_actual(self.company, self.fy)
        row = {row["account_code"]: row for row in report["rows"]}["6000"]

        self.assertNotIn("revision_count", row)
        self.assertNotIn("revised_after_posting", row)
