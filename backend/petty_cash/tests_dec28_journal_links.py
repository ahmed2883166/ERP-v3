"""«القيد يبان من الشاشة» — صندوق النثريات (٢٨ ديسمبر ٢٠٢٦).

المصروف والجرد والتسليم كلهم بيرحّلوا قيد، وشاشة الصندوق مكانتش بتعرضه
أصلًا: لا رقم ولا فتح. الشاشة بتقرأ من رد الـAPI، فالتست بيثبت إن رقم
القيد راجع في الرد للثلاثة (وقيد التسليم والجرد من حقول التسوية)، وإن
القيود نفسها مرحّلة فعلًا على الحسابات المتوقعة.
"""

from decimal import Decimal

from petty_cash.models import PettyCashCustodianHandover, PettyCashExpense
from petty_cash.tests import PettyCashTestBase, gl_balance


class PettyCashJournalVisibilityTests(PettyCashTestBase):
    def _detail(self, fund_id):
        resp = self.client.get(f"/api/petty_cash/funds/{fund_id}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data

    def test_expense_response_carries_journal_number(self):
        fund = self._create_fund()
        resp = self._expense(fund["id"], amount="500")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertIsNotNone(resp.data["journal"])
        self.assertTrue(resp.data["journal_number"])
        expense = PettyCashExpense.objects.get(pk=resp.data["id"])
        self.assertEqual(resp.data["journal_number"], expense.journal.number)
        # ونفس الرقم في تفاصيل الصندوق اللي الشاشة بتعرض منه الجدول.
        detail = self._detail(fund["id"])
        self.assertEqual(detail["expenses"][0]["journal_number"], expense.journal.number)
        self.assertEqual(gl_balance(self.company, "1020"), Decimal("9500"))

    def test_count_adjustment_journal_number(self):
        fund = self._create_fund()
        resp = self._count(fund["id"], "9400")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertIsNotNone(resp.data["adjustment_journal"])
        self.assertTrue(resp.data["adjustment_journal_number"])
        detail = self._detail(fund["id"])
        self.assertEqual(
            detail["counts"][0]["adjustment_journal_number"],
            resp.data["adjustment_journal_number"],
        )
        # فرق الجرد ٦٠٠ مرحّل على 5790.
        self.assertEqual(gl_balance(self.company, "5790"), Decimal("600"))

    def test_handover_adjustment_journal_number(self):
        fund = self._create_fund()
        self.assertEqual(self._expense(fund["id"], amount="1000").status_code, 201)
        other = self._employee("E009")
        hand = self.client.post(
            f"/api/petty_cash/funds/{fund['id']}/handover/",
            {"to_employee": other.pk, "counted_amount": "8700"},
            format="json",
        )
        self.assertEqual(hand.status_code, 201, hand.content)
        self.assertTrue(hand.data["adjustment_journal_number"])
        row = PettyCashCustodianHandover.objects.get(pk=hand.data["id"])
        self.assertEqual(hand.data["adjustment_journal_number"], row.adjustment_journal.number)
        detail = self._detail(fund["id"])
        self.assertEqual(
            detail["handovers"][0]["adjustment_journal_number"],
            row.adjustment_journal.number,
        )

    def test_no_journal_yields_null_number_not_error(self):
        """صندوق بلا مصروفات ولا جرد: الحقول الفارغة ترجع null، مش خطأ."""
        fund = self._create_fund()
        detail = self._detail(fund["id"])
        self.assertEqual(detail["expenses"], [])
        self.assertEqual(detail["counts"], [])
        self.assertEqual(detail["handovers"], [])
