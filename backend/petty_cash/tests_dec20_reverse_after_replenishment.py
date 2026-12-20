"""TRE-9: عكس مصروف صندوق نثريات بعد تجديد الصندوق — يُرفض بقرار ٢٠/١٢.

التجديد (التسوية) يحسب إعادة التعبئة على أن المصروف قائم، فعكسه بعده يرفع
رصيد الصندوق فوق المبلغ المعتمد. القاعدة: اعكس التجديد الأول، أو سجّل قيد
تصحيح — لا نعيد حساب السقف بأثر رجعي.
"""

from petty_cash.tests import PettyCashTestBase


class ReversalAfterReplenishmentTests(PettyCashTestBase):
    def test_reverse_expense_after_replenishment_is_refused(self):
        fund = self._create_fund(approved="10000", funding="10000")
        expense = self._expense(fund["id"], amount="4000", date="2026-01-10")
        self.assertEqual(expense.status_code, 201, expense.content)
        settled = self._settle(fund["id"], date="2026-01-20")
        self.assertEqual(settled.status_code, 201, settled.content)
        resp = self.client.post(f"/api/petty_cash/expenses/{expense.data['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("اتجدد", str(resp.data))

    def test_reverse_expense_dated_after_the_replenishment_is_allowed(self):
        fund = self._create_fund(approved="10000", funding="10000")
        first = self._expense(fund["id"], amount="3000", date="2026-01-10")
        self.assertEqual(first.status_code, 201, first.content)
        settled = self._settle(fund["id"], date="2026-01-15")
        self.assertEqual(settled.status_code, 201, settled.content)
        later = self._expense(fund["id"], amount="2000", date="2026-01-20")
        self.assertEqual(later.status_code, 201, later.content)
        resp = self.client.post(f"/api/petty_cash/expenses/{later.data['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
