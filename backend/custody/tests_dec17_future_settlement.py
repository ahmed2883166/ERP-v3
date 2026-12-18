"""تسوية عهدة بتاريخ مستقبلي (بند ٢/١٠ — تقرير ١٧ ديسمبر).

تسوية بتاريخ مستقبلي كانت تُطبَّق اليوم: تُغلق العهدة أو تُفتح جديدة
وتُصرف مصروفات لم تحدث بعد. تُرفض بتاریخ مستقبلي.
"""

from custody.models import Custody
from custody.tests import CustodyTestBase


class CustodyFutureSettlementTests(CustodyTestBase):
    def test_future_settlement_date_is_refused(self):
        data = self._issue()
        resp = self._settle(data["id"], [self._line("6000", "1000")], date="2027-04-01")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مستقبلي", str(resp.data))
        custody = Custody.objects.get(pk=data["id"])
        self.assertEqual(custody.status, Custody.Status.OPEN)
