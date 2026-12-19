"""M-082 — رصيد صندوق النثريات في القائمة يتجاهل فروق تسليم الأمين.

قبل الإصلاح: قائمة الصناديق تجمع فروق الجرد فقط (`_adjustments_total` من
`PettyCashCount`)، وفروق التسليم تُسقط — فصندوق 5,000 فيه عجز تسليم 200
يظهر 5,000 في القائمة و4,800 في الكشف التفصيلي.
بعد الإصلاح: تجميع فروق التسليم يدخل الرصيد، فرصيد القائمة = رصيد الكشف.
"""

from decimal import Decimal

from petty_cash.tests import PettyCashTestBase


def _rows(response):
    data = response.data
    if isinstance(data, dict) and "results" in data:
        data = data["results"]
    return {row["id"]: row for row in data}


class FundListBalanceTests(PettyCashTestBase):
    def test_list_balance_includes_handover_shortage(self):
        fund = self._create_fund(approved="5000", funding="5000")
        other = self._employee("E009")
        hand = self.client.post(
            f"/api/petty_cash/funds/{fund['id']}/handover/",
            {"to_employee": other.pk, "counted_amount": "4800"},
            format="json",
        )
        self.assertEqual(hand.status_code, 201, hand.content)
        self.assertEqual(Decimal(hand.data["difference"]), Decimal("-200"))

        listing = self.client.get("/api/petty_cash/funds/")
        self.assertEqual(listing.status_code, 200, listing.content)
        rows = _rows(listing)
        # عجز 200 في التسليم: الرصيد 4,800 لا 5,000.
        self.assertEqual(Decimal(rows[fund["id"]]["current_balance"]), Decimal("4800"))

        detail = self.client.get(f"/api/petty_cash/funds/{fund['id']}/")
        self.assertEqual(detail.status_code, 200, detail.content)
        # القائمة والكشف يقولان الرقم نفسه.
        self.assertEqual(
            Decimal(rows[fund["id"]]["current_balance"]),
            Decimal(detail.data["current_balance"]),
        )

    def test_list_balance_still_counts_inventory_surplus(self):
        """حارس انحدار: فروق الجرد (زيادة) تفضل محسوبة زي الأول."""
        fund = self._create_fund(approved="5000", funding="5000")
        count = self.client.post(
            f"/api/petty_cash/funds/{fund['id']}/count/",
            {"count_date": "2026-01-20", "counted_amount": "5150"},
            format="json",
        )
        self.assertEqual(count.status_code, 201, count.content)
        listing = self.client.get("/api/petty_cash/funds/")
        rows = _rows(listing)
        self.assertEqual(Decimal(rows[fund["id"]]["current_balance"]), Decimal("5150"))
