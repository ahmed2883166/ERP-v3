"""M-082: رصيد صندوق النثريات في القائمة يضم فروق تسليم الأمين.

الاستعلام كان يجمع فروق الجرد وحدها، فصندوق 5,000 عليه عجز تسليم 200
يظهر 5,000 في القائمة بينما رصيده الحقيقي 4,800 (كما في الموديل).
"""

from decimal import Decimal

from petty_cash.models import PettyCashFund
from petty_cash.tests import PettyCashTestBase


class PettyCashListBalanceTests(PettyCashTestBase):
    def test_list_balance_includes_handover_difference(self):
        fund = self._create_fund(approved="5000", funding="5000")
        other = self._employee("E082")
        hand = self.client.post(
            f"/api/petty_cash/funds/{fund['id']}/handover/",
            {"to_employee": other.pk, "counted_amount": "4800"},
            format="json",
        )
        self.assertEqual(hand.status_code, 201, hand.content)
        self.assertEqual(Decimal(hand.data["difference"]), Decimal("-200"))

        row = PettyCashFund.objects.get(pk=fund["id"])
        self.assertEqual(row.current_balance, Decimal("4800"))

        resp = self.client.get("/api/petty_cash/funds/")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.data["results"] if isinstance(resp.data, dict) else resp.data
        listed = next(r for r in rows if r["id"] == fund["id"])
        self.assertEqual(Decimal(listed["current_balance"]), Decimal("4800"))
