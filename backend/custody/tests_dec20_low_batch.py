"""TRE-12 (منخفض): تسوية عهدة رجعية قبل تسوية سابقة.

تسوية ثانية بتاريخ يسبق تسوية مسجلة كانت تُرحّل حركة نقد في الماضي بعد
حركة لاحقة، فتُعاد كتابة خط زمن النقد على العهدة نفسها.
"""

from custody.models import Custody

from .tests import CustodyTestBase


class RetroactiveSettlementTests(CustodyTestBase):
    def test_settlement_before_previous_one_is_refused(self):
        data = self._issue(amount="5000")
        first = self._settle(data["id"], [self._line("6000", "1000")], returned="1000", date="2027-01-20")
        self.assertEqual(first.status_code, 201, first.content)
        second = self._settle(data["id"], [self._line("6000", "500", ref="إيصال 2")], date="2027-01-15")
        self.assertEqual(second.status_code, 400, second.content)
        self.assertIn("تسوية سابقة", str(second.data))
        custody = Custody.objects.get(pk=data["id"])
        self.assertNotEqual(custody.status, Custody.Status.CLOSED)

    def test_settlement_on_or_after_previous_date_is_accepted(self):
        data = self._issue(amount="5000")
        first = self._settle(data["id"], [self._line("6000", "1000")], returned="1000", date="2027-01-20")
        self.assertEqual(first.status_code, 201, first.content)
        second = self._settle(data["id"], [self._line("6000", "500", ref="إيصال 2")], date="2027-01-20")
        self.assertEqual(second.status_code, 201, second.content)
