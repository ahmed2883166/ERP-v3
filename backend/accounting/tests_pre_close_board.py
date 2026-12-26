"""اختبارات لوحة «قبل ما تقفل السنة» (accounting/pre_close_board.py).

القواعد المختبرة:
- سنة بلا أي عمل معلّق: اللوحة تقول «جاهزة للإقفال» وكل مجموعاتها سليمة.
- كل مانع من موانع الإقفال يظهر في مجموعته بعدده ومبلغ صفوفه، والمبلغ
  يأتي من صفوف المانع نفسها لا من حساب ثانٍ.
- مانع بطبيعته بلا مبلغ (شهر بلا دورة مرتبات) يظهر بلا مبلغ (None) لا صفرًا.
- مانع نوعه غير معروف للوحة يسقط في «موانع أخرى» بدل أن يختفي.
- الـendpoint يرجع نفس ما تحسبه الخدمة، ولا يفتحه محاسب فرع.
"""

import datetime
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import ChartOfAccount, JournalEntry, JournalLine
from accounting.pre_close_board import pre_close_board
from accounting.tests import make_company
from core.models import Branch, User
from core.services import create_fiscal_year
from permissions.services import assign_role, seed_default_roles


def _draft_journal(company, entry_date, amount, description="قيد مسودة اختبار"):
    """قيد مسودة متوازن بمبلغ معروف — المانع الذي ترصده اللوحة."""
    entry = JournalEntry.objects.create(
        company=company,
        entry_date=entry_date,
        description=description,
        status=JournalEntry.Status.DRAFT,
    )
    debit_account = ChartOfAccount.objects.get(company=company, code="1000")
    credit_account = ChartOfAccount.objects.get(company=company, code="4000")
    JournalLine.objects.create(entry=entry, account=debit_account, debit=amount, credit=Decimal("0"))
    JournalLine.objects.create(entry=entry, account=credit_account, debit=Decimal("0"), credit=amount)
    return entry


class PreCloseBoardTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.fy = create_fiscal_year(self.company, 2024)

    def test_clean_year_is_ready(self):
        board = pre_close_board(self.company, self.fy)

        self.assertTrue(board["ready"])
        self.assertTrue(board["can_close"])
        self.assertEqual(board["blockers_count"], 0)
        self.assertIsNone(board["blockers_total"])
        self.assertTrue(all(section["ok"] for section in board["sections"]))

    def test_draft_journal_row_carries_count_and_amount(self):
        _draft_journal(self.company, datetime.date(2024, 6, 10), Decimal("1500.00"))

        board = pre_close_board(self.company, self.fy)

        self.assertFalse(board["ready"])
        journals = next(section for section in board["sections"] if section["key"] == "journals")
        row = next(item for item in journals["rows"] if item["kind"] == "draft_journals")
        self.assertEqual(row["count"], 1)
        # المبلغ من سطور القيد نفسه (مدين = دائن = 1500).
        self.assertEqual(row["amount"], "1500.00")
        self.assertEqual(journals["amount"], "1500.00")
        self.assertEqual(board["blockers_total"], "1500.00")
        # المسار الذي يفتحه زر «افتح» موجود.
        self.assertEqual(row["path"], "/accounting/journals")

    def test_amountless_blocker_is_not_zero(self):
        """مانع بلا مبلغ يظهر None: صفر كان يوهم بأن له مبلغًا صفريًا."""
        blockers = [
            {
                "kind": "payroll_months_missing",
                "title": "أشهر بلا دورة مرتبات",
                "path": "/hr/payroll",
                "count": 2,
                "amount": None,
                "amount_rows": 0,
                "items": [],
                "hint": "",
            }
        ]
        with patch(
            "accounting.pre_close_board.preview_close",
            return_value={"blockers": blockers, "notices": [], "can_close": False, "net_profit": "0.00"},
        ):
            board = pre_close_board(self.company, self.fy)

        other = next(section for section in board["sections"] if section["key"] == "other")
        row = next(item for item in other["rows"] if item["kind"] == "payroll_months_missing")
        self.assertIsNone(row["amount"])
        self.assertEqual(row["count"], 2)
        self.assertIsNone(board["blockers_total"])

    def test_unknown_blocker_kind_lands_in_other_section(self):
        """مانع جديد في closing.py لا يختفي من اللوحة لأنه غير مذكور فيها."""
        blockers = [
            {
                "kind": "brand_new_blocker",
                "title": "مانع جديد",
                "path": "/somewhere",
                "count": 1,
                "amount": "250.00",
                "amount_rows": 1,
                "items": [],
                "hint": "",
            }
        ]
        with patch(
            "accounting.pre_close_board.preview_close",
            return_value={"blockers": blockers, "notices": [], "can_close": False, "net_profit": "0.00"},
        ):
            board = pre_close_board(self.company, self.fy)

        other = next(section for section in board["sections"] if section["key"] == "other")
        self.assertEqual([row["kind"] for row in other["rows"]], ["brand_new_blocker"])
        self.assertEqual(board["blockers_total"], "250.00")

    def test_notices_are_review_only(self):
        """التنبيهات غير المانعة تُعرض للمراجعة ولا تُحسب ضمن الموانع."""
        notices = [
            {
                "kind": "cheques_open",
                "title": "شيكات مفتوحة",
                "path": "/cheques",
                "count": 1,
                "amount": "6750.00",
                "amount_rows": 1,
                "items": [],
                "hint": "",
            }
        ]
        with patch(
            "accounting.pre_close_board.preview_close",
            return_value={"blockers": [], "notices": notices, "can_close": True, "net_profit": "0.00"},
        ):
            board = pre_close_board(self.company, self.fy)

        self.assertTrue(board["ready"])
        self.assertEqual(board["notices_count"], 1)
        self.assertEqual(board["review"]["amount"], "6750.00")
        self.assertIsNone(board["blockers_total"])


class PreCloseBoardEndpointTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.fy = create_fiscal_year(self.company, 2024)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _url(self):
        return f"/api/core/fiscal-years/{self.fy.pk}/pre_close_board/?company={self.company.pk}"

    def test_endpoint_returns_board(self):
        _draft_journal(self.company, datetime.date(2024, 6, 10), Decimal("900.00"))

        response = self.client.get(self._url())

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["fiscal_year"], self.fy.pk)
        self.assertFalse(body["ready"])
        self.assertEqual(body["blockers_total"], "900.00")
        self.assertEqual([section["key"] for section in body["sections"]][0], "invoices")

    def test_branch_accountant_is_refused(self):
        """اللوحة تجمع أرقام الشركة كلها: محاسب فرع لا يقرؤها."""
        roles = seed_default_roles(self.company)
        branch = Branch.objects.filter(company=self.company).first()
        branch_user = User.objects.create_user(
            username="branch-accountant",
            password="pass-12345",
            company=self.company,
        )
        assign_role(branch_user, roles["accountant"], self.company, branch)
        client = APIClient()
        client.force_authenticate(user=branch_user)

        response = client.get(self._url())

        self.assertIn(response.status_code, (403, 400))
