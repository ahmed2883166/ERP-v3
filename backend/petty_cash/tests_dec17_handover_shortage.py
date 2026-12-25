"""عجز تسليم الصندوق (بند ٢/١١ — تقرير ١٧ ديسمبر).

صندوق 10,000، مصروف 1,000 (المتبقي 9,000)، تسليم بعدّ 8,700: العجز 300
كان يُسجَّل على التسليم وحده بلا قيد، فيُغلق الصندوق ويُردّ للخزينة 9,000
والنقد 8,700 — 300 تختفي. الآن يُرحَّل الفرق فورًا على 5790/1020.
"""

from decimal import Decimal

from petty_cash.models import PettyCashCustodianHandover as PettyCashHandover, PettyCashFund
from petty_cash.tests import PettyCashTestBase, gl_balance


class HandoverShortageTests(PettyCashTestBase):
    def test_shortage_at_handover_is_posted_and_reaches_the_close(self):
        fund = self._create_fund(approved="10000", funding="10000")
        resp = self._expense(fund["id"], amount="1000")
        self.assertEqual(resp.status_code, 201, resp.content)
        other = self._employee("E003")
        hand = self.client.post(
            f"/api/petty_cash/funds/{fund['id']}/handover/",
            {"to_employee": other.pk, "counted_amount": "8700"},
            format="json",
        )
        self.assertEqual(hand.status_code, 201, hand.content)
        self.assertEqual(Decimal(hand.data["difference"]), Decimal("-300"))
        # العجز رُحّل: 5790 مدين 300، و1020 على النقد المعدود فعلًا.
        self.assertEqual(gl_balance(self.company, "5790"), Decimal("300"))
        self.assertEqual(gl_balance(self.company, "1020"), Decimal("8700"))
        fund_row = PettyCashFund.objects.get(pk=fund["id"])
        self.assertEqual(fund_row.current_balance, Decimal("8700"))
        hand_row = PettyCashHandover.objects.get(pk=hand.data["id"])
        self.assertIsNotNone(hand_row.adjustment_journal_id)
        self.assertEqual(hand_row.adjustment_journal.status, "POSTED")
        # الإغلاق يردّ 8,700 لا 9,000.
        close = self.client.post(
            f"/api/petty_cash/funds/{fund['id']}/close/", {"treasury_account": self.cash.pk}, format="json"
        )
        self.assertEqual(close.status_code, 200, close.content)
        self.assertEqual(gl_balance(self.company, "1020"), Decimal("0"))

    def test_fund_list_shows_balance_after_handover_shortage(self):
        """M-082: القائمة كانت تعرض 9,000 بعد عجز 300 لأن التجميع للجرد وحده.

        الرصيد في كشف الصندوق كان 8,700 (يضم فروق التسليم)، وفي القائمة
        9,000 (تجميع فروق الجرد وحدها) — نفس الصندوق برقمين. القائمة صارت
        تجمع فروق التسليم مع الجرد، والرصيدان يتطابقان.
        """
        fund = self._create_fund(approved="10000", funding="10000")
        self.assertEqual(self._expense(fund["id"], amount="1000").status_code, 201)
        other = self._employee("E004")
        hand = self.client.post(
            f"/api/petty_cash/funds/{fund['id']}/handover/",
            {"to_employee": other.pk, "counted_amount": "8700"},
            format="json",
        )
        self.assertEqual(hand.status_code, 201, hand.content)
        listed = self.client.get("/api/petty_cash/funds/")
        self.assertEqual(listed.status_code, 200, listed.content)
        rows = listed.data["results"] if "results" in listed.data else listed.data
        row = next(r for r in rows if r["id"] == fund["id"])
        self.assertEqual(Decimal(row["current_balance"]), Decimal("8700.00"))
        self.assertEqual(Decimal(row["adjustments_total"]), Decimal("-300.00"))
        # الكشف التفصيلي والصف في القائمة يقولان الرقم نفسه.
        detail = self.client.get(f"/api/petty_cash/funds/{fund['id']}/")
        self.assertEqual(detail.status_code, 200, detail.content)
        self.assertEqual(Decimal(detail.data["current_balance"]), Decimal(row["current_balance"]))
