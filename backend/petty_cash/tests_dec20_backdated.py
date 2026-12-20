"""مصروف نثريات بتاريخ قبل آخر جرد/تسوية.

مراجعة مستقلة: الحارس «مفيش حركة قبل آخر حركة» موجود على التسوية والجرد
والتسليم، ومش على الصرف. مصروف بتاريخ أقدم من جرد مسجَّل يغيّر الرصيد
الذي حُسب عليه فرق الجرد، فيصير الفرق بلا أساس.
"""

from .tests import PettyCashTestBase


class BackdatedExpenseTests(PettyCashTestBase):
    def _active_fund(self, amount="10000"):
        return self._create_fund(approved=amount, funding=amount)["id"]

    def test_expense_before_last_count_is_refused(self):
        fund_id = self._active_fund()
        self.assertEqual(self._expense(fund_id, amount="1000", date="2026-01-10").status_code, 201)
        counted = self._count(fund_id, counted="9000", date="2026-01-25")
        self.assertEqual(counted.status_code, 201, counted.content)
        late = self._expense(fund_id, amount="500", date="2026-01-05")
        self.assertEqual(late.status_code, 400, late.content)
        self.assertIn("آخر جرد", str(late.data))

    def test_expense_before_last_settlement_is_refused(self):
        fund_id = self._active_fund()
        self.assertEqual(self._expense(fund_id, amount="1000", date="2026-01-10").status_code, 201)
        settled = self._settle(fund_id, amount="1000", date="2026-01-20")
        self.assertEqual(settled.status_code, 201, settled.content)
        late = self._expense(fund_id, amount="500", date="2026-01-15")
        self.assertEqual(late.status_code, 400, late.content)
        self.assertIn("آخر تسوية", str(late.data))

    def test_expense_after_last_count_is_accepted(self):
        fund_id = self._active_fund()
        self.assertEqual(self._expense(fund_id, amount="1000", date="2026-01-10").status_code, 201)
        self.assertEqual(self._count(fund_id, counted="9000", date="2026-01-25").status_code, 201)
        after = self._expense(fund_id, amount="500", date="2026-01-26")
        self.assertEqual(after.status_code, 201, after.content)
