"""عكس قيد مصروف صندوق نثريات من اليومية (بند ٢/٥ — تقرير ١٧ ديسمبر).

عكس قيد المصروف من اليومية بعد إغلاق الصندوق كان يترك 500 يتيمة على 1020:
الدفتر أعاد المبلغ للصندوق الذي أغلق وردّ متبقيه للخزينة، والمستند بقي
«مرحّلًا». القاعدة: قيد المستند يُعكس بعكس المستند من شاشته.
"""

from decimal import Decimal

from accounting.services import reverse_journal
from petty_cash.models import PettyCashExpense
from petty_cash.tests import PettyCashTestBase, gl_balance


class PettyCashExpenseJournalGuardTests(PettyCashTestBase):
    def test_expense_journal_cannot_be_reversed_from_the_ledger(self):
        fund = self._create_fund()
        resp = self._expense(fund["id"], amount="500")
        self.assertEqual(resp.status_code, 201, resp.content)
        expense = PettyCashExpense.objects.get(pk=resp.data["id"])
        with self.assertRaisesMessage(ValueError, "شاشة النثريات"):
            reverse_journal(expense.journal, created_by=self.user)
        expense.refresh_from_db()
        self.assertEqual(expense.status, PettyCashExpense.Status.POSTED)
        self.assertEqual(expense.journal.status, "POSTED")
        # رصيد الصندوق في الدفتر كما هو (10,000 − 500).
        self.assertEqual(gl_balance(self.company, "1020"), Decimal("9500"))

    def test_document_reversal_still_works(self):
        fund = self._create_fund()
        resp = self._expense(fund["id"], amount="500")
        expense = PettyCashExpense.objects.get(pk=resp.data["id"])
        rev = self.client.post(f"/api/petty_cash/expenses/{expense.pk}/reverse/", {}, format="json")
        self.assertIn(rev.status_code, (200, 201), rev.content)
        expense.refresh_from_db()
        self.assertEqual(expense.status, PettyCashExpense.Status.REVERSED)
        self.assertEqual(expense.journal.status, "REVERSED")
        self.assertEqual(gl_balance(self.company, "1020"), Decimal("10000"))
