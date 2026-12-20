"""البنود العالية في الموازنات (٢٠ ديسمبر ٢٠٢٦) — ١٦٠ · ١٦١ · ١٦٣.

١٦٠ حفظ شبكة الموازنة كان يكتب الموازنة بلا أي حدث تدقيق: رقمٌ يُقارَن به
     الصرف يُعدَّل أو يُحذف من الشبكة بلا سجل، فلا يُعرف من غيّره ولا من
     كم إلى كم. الآن كل صف مكتوب أو محدوف يُسجَّل بحدثه (create/update/
     delete) على نفس نوع مورد مسار CRUD (budget_line).

١٦١ حارس الموازنة كان يقرأ الفعلي من أول الشهر حتى **تاريخ القيد**، فقيد
     مؤرَّخ رجعيًا في شهر له قيود لاحقة يمرّ بلا تحذير ويصبح مجموع الشهر
     فوق الموازنة. الفحص الآن على الشهر كله.

١٦٣ سطر الموازنة على حساب أب لم يكن يحكم شيئًا: القيود تُرحَّل على الأبناء،
     والحارس والتقرير يقرآن حركة الحساب نفسه فقط. الآن سطر الأب يقابل سقفه
     مجموع شجرته في الحارس وفي التقرير، والأبناء لا يظهرون سطورًا مستقلة
     تحت أب له سطر (وإلا حُسبوا مرتين في الإجماليات).
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import ChartOfAccount
from accounting.services import BudgetOverrunConfirmationRequired, get_account, post_journal
from audit.models import AuditLog
from budgets.models import BudgetLine
from budgets.services import budget_vs_actual
from budgets.tests import make_company
from core.services import create_fiscal_year

GRID_URL = "/api/budgets/lines/save-grid/"


class BudgetGridAuditTests(TestCase):
    """بند ١٦٠ — حفظ الشبكة يُسجَّل في سجل التدقيق."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.fy = create_fiscal_year(self.company, 2026)
        self.expense = get_account(self.company, "6000")

    def _save(self, lines):
        resp = self.client.post(GRID_URL, {"fiscal_year": self.fy.pk, "lines": lines}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def _events(self, action):
        return AuditLog.objects.filter(company=self.company, resource_type="budget_line", action=action).order_by(
            "created_at"
        )

    def test_grid_create_update_delete_are_audited(self):
        self._save([{"account": self.expense.pk, "month": 1, "amount": "500"}])

        created = self._events("create")
        self.assertEqual(created.count(), 1)
        self.assertEqual(created.first().details["snapshot"]["amount"], "500.00")

        self._save([{"account": self.expense.pk, "month": 1, "amount": "900"}])

        updated = self._events("update")
        self.assertEqual(updated.count(), 1)
        change = updated.first().details["changes"][0]
        self.assertEqual(change["field"], "amount")
        self.assertEqual(change["old"], "500.00")
        self.assertEqual(change["new"], "900.00")

        # الحذف الفعلي من شاشة السطر (DELETE) — لا بإدخال صفر في الشبكة.
        line = BudgetLine.objects.get(company=self.company)
        resp = self.client.delete(f"/api/budgets/lines/{line.pk}/")
        self.assertEqual(resp.status_code, 204, resp.content)

        deleted = self._events("delete")
        self.assertEqual(deleted.count(), 1)
        self.assertEqual(deleted.first().details["snapshot"]["amount"], "900.00")
        self.assertFalse(BudgetLine.objects.filter(company=self.company).exists())

    def test_unchanged_grid_save_writes_no_update_event(self):
        self._save([{"account": self.expense.pk, "month": 2, "amount": "300"}])
        self._save([{"account": self.expense.pk, "month": 2, "amount": "300"}])

        self.assertEqual(self._events("update").count(), 0)
        self.assertEqual(self._events("create").count(), 1)


class BackdatedEntryBudgetGuardTests(TestCase):
    """بند ١٦١ — قيد رجعي يُقاس على مجموع الشهر لا حتى تاريخه."""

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
            amount=Decimal("100"),
        )

    def _spend(self, amount, day, confirm=False):
        return post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 1, day),
            description="مصروف",
            lines=[
                {"account": self.expense, "debit": Decimal(amount), "credit": Decimal("0")},
                {"account": self.cash, "debit": Decimal("0"), "credit": Decimal(amount)},
            ],
            confirm_negative_treasury=True,
            confirm_budget_overrun=confirm,
        )

    def test_backdated_entry_cannot_hide_behind_earlier_date(self):
        self._spend("60", day=20)

        # قيد مؤرَّخ قبل القيد المرحّل: فعلي «حتى تاريخه» صفر، لكن مجموع
        # الشهر ١٢٠ على موازنة ١٠٠ — يجب أن يوقف حتى التأكيد.
        with self.assertRaises(BudgetOverrunConfirmationRequired) as ctx:
            self._spend("60", day=5)

        warning = ctx.exception.warnings[0]
        self.assertEqual(warning["account_code"], "6000")
        self.assertEqual(warning["actual_before"], Decimal("60.00"))
        self.assertEqual(warning["actual_after"], Decimal("120.00"))

    def test_entry_within_month_budget_still_passes(self):
        self._spend("60", day=20)
        self._spend("40", day=5)

        self.assertEqual(
            BudgetLine.objects.filter(company=self.company, account=self.expense).count(),
            1,
        )


class ParentAccountBudgetTests(TestCase):
    """بند ١٦٣ — سطر موازنة على حساب أب يحكم شجرته في الحارس والتقرير."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.fy = create_fiscal_year(self.company, 2026)
        self.parent = get_account(self.company, "6000")
        self.child_a = ChartOfAccount.objects.create(
            company=self.company, code="6001", name_ar="مصروف فرعي أ", kind="expense", parent=self.parent
        )
        self.child_b = ChartOfAccount.objects.create(
            company=self.company, code="6002", name_ar="مصروف فرعي ب", kind="expense", parent=self.parent
        )
        self.cash = get_account(self.company, "1000")
        BudgetLine.objects.create(
            company=self.company,
            fiscal_year=self.fy,
            account=self.parent,
            month=1,
            amount=Decimal("100"),
        )

    def _spend(self, account, amount, confirm=False):
        return post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 1, 15),
            description="مصروف فرعي",
            lines=[
                {"account": account, "debit": Decimal(amount), "credit": Decimal("0")},
                {"account": self.cash, "debit": Decimal("0"), "credit": Decimal(amount)},
            ],
            confirm_negative_treasury=True,
            confirm_budget_overrun=confirm,
        )

    def test_child_spending_is_checked_against_parent_budget(self):
        self._spend(self.child_a, "60")

        with self.assertRaises(BudgetOverrunConfirmationRequired) as ctx:
            self._spend(self.child_b, "50")

        warning = ctx.exception.warnings[0]
        self.assertEqual(warning["account_code"], "6000")
        self.assertEqual(warning["actual_before"], Decimal("60.00"))
        self.assertEqual(warning["actual_after"], Decimal("110.00"))
        self.assertTrue(warning["includes_children"])

    def test_report_rolls_children_into_parent_row(self):
        self._spend(self.child_a, "60")
        self._spend(self.child_b, "50", confirm=True)

        report = budget_vs_actual(self.company, self.fy)
        rows = {row["account_code"]: row for row in report["rows"]}

        self.assertIn("6000", rows)
        self.assertNotIn("6001", rows)
        self.assertNotIn("6002", rows)
        self.assertEqual(rows["6000"]["budgeted"], "100.00")
        self.assertEqual(rows["6000"]["actual"], "110.00")
        self.assertTrue(rows["6000"]["overrun"])
        self.assertTrue(rows["6000"]["includes_children"])
        self.assertEqual(rows["6000"]["aggregated_accounts"], 2)
        # الإجماليات من السطر المجمَّع وحده — لا عدّ مزدوج للأبناء.
        self.assertEqual(report["totals"]["expense"]["actual"], "110.00")

    def test_child_with_own_budget_is_still_checked(self):
        BudgetLine.objects.create(
            company=self.company,
            fiscal_year=self.fy,
            account=self.child_a,
            month=1,
            amount=Decimal("20"),
        )

        with self.assertRaises(BudgetOverrunConfirmationRequired) as ctx:
            self._spend(self.child_a, "30")

        # السطر الأخص وحده تحذيره هنا: ٣٠ على موازنة ٢٠ — والأب ما زال
        # تحت سقفه (٣٠ من ١٠٠) فلا تحذير عليه.
        codes = [warning["account_code"] for warning in ctx.exception.warnings]
        self.assertEqual(codes, ["6001"])

        # الترحيل بعد التأكيد — ثم التقرير على القيد المرحّل فعلًا.
        self._spend(self.child_a, "30", confirm=True)

        report = budget_vs_actual(self.company, self.fy)
        rows = {row["account_code"]: row for row in report["rows"]}
        self.assertIn("6001", rows)
        self.assertEqual(rows["6000"]["actual"], "30.00")
        # السطر الفرعي معروض بسقفه، لكن مبلغه داخل الأب — لا يُجمع مرتين.
        self.assertTrue(rows["6001"]["nested"])
        self.assertEqual(report["totals"]["expense"]["actual"], "30.00")
        self.assertEqual(report["totals"]["expense"]["budgeted"], "100.00")
