"""AST-11: عكس في فترة لاحقة + إعادة ترحيل في الفترة الأصلية يضاعف السنة الأصلية.

العكس الافتراضي يقع «النهاردة» (سياسة L-003) والبديل يُسجَّل في الشهر
الأصلي: السنة الأصلية تحمل المصروف الأصلي + البديل، والعكس معلّق في سنة
أخرى. الحارس يمنع المسار المزدوج صامتًا ويقول للمحاسب الطريق الصحيح.
"""

import datetime
from decimal import Decimal

from accounting.services import effective_journal_lines

from .tests import AccrualsTestBase


def month_expense(company, year, month):
    start = datetime.date(year, month, 1)
    end = datetime.date(year, month + 1, 1) - datetime.timedelta(days=1)
    lines = effective_journal_lines(company).filter(
        account__code="6000", entry__entry_date__gte=start, entry__entry_date__lte=end
    )
    return sum((line.debit - line.credit for line in lines), Decimal("0"))


class RepostAfterLaterReversalTests(AccrualsTestBase):
    def _reverse(self, accrual_id):
        return self.client.post(f"/api/accruals/accruals/{accrual_id}/reverse/", {}, format="json")

    def test_repost_in_the_original_month_after_a_later_reversal_is_refused(self):
        accrual = self._record_accrual(date="2025-01-10")
        self.assertEqual(month_expense(self.company, 2025, 1), Decimal("12000.00"))

        resp = self._reverse(accrual["id"])
        self.assertIn(resp.status_code, (200, 202), resp.content)
        # العكس وقع في فترة لاحقة: يناير 2025 لسه حامل المصروف الأصلي.
        self.assertEqual(month_expense(self.company, 2025, 1), Decimal("12000.00"))

        # إعادة ترحيل البديل في الشهر الأصلي كانت تضاعف مصروف 2025.
        resp = self.client.post(
            "/api/accruals/accruals/",
            {
                "expense_account": self.exp6000.pk,
                "amount": "12000",
                "description": "إيجار يناير (بديل)",
                "due_date": "2025-01-31",
                "record_date": "2025-01-20",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("تضاعف", str(resp.data))
        self.assertEqual(month_expense(self.company, 2025, 1), Decimal("12000.00"))

    def test_repost_in_the_reversal_period_is_allowed(self):
        accrual = self._record_accrual(date="2025-01-10")
        self._reverse(accrual["id"])
        resp = self.client.post(
            "/api/accruals/accruals/",
            {
                "expense_account": self.exp6000.pk,
                "amount": "12000",
                "description": "إيجار يناير (بديل بفترة العكس)",
                "due_date": "2026-12-31",
                "record_date": "2026-12-15",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
