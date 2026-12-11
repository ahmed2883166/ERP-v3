"""عكس إعادة تعبئة صندوق النثريات: يُرفض إن كان رصيد الصندوق أقل من مبلغها.

أرقام محسوبة يدويًا: تمويل 10,000، مصروف 4,000 (رصيد 6,000)،
إعادة تعبئة 4,000 (رصيد 10,000)، مصروف 7,000 (رصيد 3,000 < 4,000)
فيُرفض العكس؛ وبعد عكس المصروف الثاني (رصيد 10,000) يمر العكس
فيعود الرصيد 6,000.
"""

from decimal import Decimal

from petty_cash.models import PettyCashSettlement
from petty_cash.tests import PettyCashTestBase, gl_balance


class ReverseSettlementBalanceGuardTests(PettyCashTestBase):
    def test_reverse_refused_when_balance_below_refill_then_allowed(self):
        fund = self._create_fund(approved="10000", funding="10000")
        self._expense(fund["id"], amount="4000")
        settlement = self._settle(fund["id"]).data
        self.assertEqual(Decimal(settlement["replenishment_amount"]), Decimal("4000"))
        expense2 = self._expense(fund["id"], amount="7000", date="2026-01-21").data

        resp = self.client.post(f"/api/petty_cash/settlements/{settlement['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("أقل من مبلغ إعادة التعبئة", resp.content.decode())
        # لا شيء تغيّر: التسوية مرحّلة والرصيد 3,000 في الصندوق والدفتر.
        self.assertEqual(
            PettyCashSettlement.objects.get(pk=settlement["id"]).status,
            PettyCashSettlement.Status.POSTED,
        )
        detail = self.client.get(f"/api/petty_cash/funds/{fund['id']}/").data
        self.assertEqual(Decimal(detail["current_balance"]), Decimal("3000"))
        self.assertEqual(gl_balance(self.company, "1020"), Decimal("3000"))

        # عكس المصروف الثاني يعيد الرصيد إلى 10,000 فيمر عكس التعبئة.
        resp = self.client.post(f"/api/petty_cash/expenses/{expense2['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(f"/api/petty_cash/settlements/{settlement['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "REVERSED")
        detail = self.client.get(f"/api/petty_cash/funds/{fund['id']}/").data
        self.assertEqual(Decimal(detail["current_balance"]), Decimal("6000"))
        self.assertEqual(gl_balance(self.company, "1020"), Decimal("6000"))
