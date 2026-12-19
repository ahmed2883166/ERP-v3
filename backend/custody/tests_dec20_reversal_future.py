"""TRE-2 — عكس تسوية عهدة بتاريخ مستقبلي مرفوض.

عكس بتاريخ لم يأتِ بعد كان يفتح العهدة اليوم ويترك قيد العكس معلقًا في
المستقبل، فتُسوّى العهدة ثانية عند وصول التاريخ وتتضاعف المصروفات.
"""

import datetime

from custody.tests import CustodyTestBase


class CustodySettlementFutureReversalTests(CustodyTestBase):
    # «اليوم» في هذه القاعدة 2027-03-01.

    def _settled(self):
        data = self._issue(amount="1000")
        resp = self._settle(data["id"], [self._line("6000", "1000")])
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def test_future_reversal_date_refused(self):
        settlement_id = self._settled()
        future = (datetime.date(2027, 3, 1) + datetime.timedelta(days=30)).isoformat()
        resp = self.client.post(
            f"/api/custody/settlements/{settlement_id}/reverse/",
            {"reversal_date": future},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("المستقبل", resp.content.decode("utf-8"))

    def test_today_reversal_still_allowed(self):
        settlement_id = self._settled()
        resp = self.client.post(
            f"/api/custody/settlements/{settlement_id}/reverse/",
            {"reversal_date": "2027-03-01"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
