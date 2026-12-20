"""عكس تسوية عهدة بتاريخ صريح في فترة مقفلة: رفض صريح لا نقل صامت.

القاعدة في ``reverse_journal``: تاريخ صريح وفترته مقفولة ⇒ رفض. مسار
تسوية العهدة يمرّر تاريخًا صريحًا، فكان لازم يتغطّى: الفترة المفتوحة
تمشي، والمقفولة ترفض برسالة بدل ما العكس يقع في شهر تاني بصمت.
"""

import datetime

from core.models import Period

from .services import reverse_settlement
from .tests import CustodyTestBase


class ClosedPeriodSettlementReversalTests(CustodyTestBase):
    def _posted_settlement(self):
        custody = self._issue(amount="5000", date="2027-01-05")
        resp = self._settle(custody["id"], [self._line("6000", "3000")], returned="2000", date="2027-01-20")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _close_january(self):
        Period.objects.filter(
            fiscal_year__company=self.company,
            start_date__lte=datetime.date(2027, 1, 25),
            end_date__gte=datetime.date(2027, 1, 25),
        ).update(is_closed=True)

    def test_explicit_reversal_date_in_a_closed_period_is_refused(self):
        settlement = self._posted_settlement()
        self._close_january()

        with self.assertRaises(ValueError) as caught:
            reverse_settlement(settlement["id"], actor=self.user, reversal_date=datetime.date(2027, 1, 25))
        self.assertIn("مقفلة", str(caught.exception))

    def test_explicit_reversal_date_in_an_open_period_goes_through(self):
        settlement = self._posted_settlement()
        self._close_january()

        reversal = reverse_settlement(settlement["id"], actor=self.user, reversal_date=datetime.date(2027, 2, 5))
        self.assertEqual(reversal.status, "REVERSED")
