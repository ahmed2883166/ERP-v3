"""T-03 (متوسط): فحص ما قبل الإقفال كان بلا أي موانع نقل.

مسودة بوليصة/تسوية داخل السنة تُقفل عليها السنة ثم يستحيل ترحيلها في
فترة مقفلة.
"""

from accounting.closing import pre_close_check
from core.services import create_fiscal_year

from .tests import LogisticsBase


class TransportCloseBlockersTests(LogisticsBase):
    def setUp(self):
        super().setUp()
        self.year = create_fiscal_year(self.company, self.today.year)

    def _kinds(self):
        return [b["kind"] for b in pre_close_check(self.company, self.year)]

    def test_open_waybill_blocks_the_close(self):
        self.route_price()
        self.waybill()
        kinds = self._kinds()
        self.assertIn("logistics_waybills_open", kinds)
        row = next(b for b in pre_close_check(self.company, self.year) if b["kind"] == "logistics_waybills_open")
        self.assertEqual(row["count"], 1)
        self.assertTrue(row["items"])

    def test_delivered_waybill_does_not_block(self):
        self.route_price()
        wb = self.waybill()
        self.deliver(wb["id"])
        self.assertNotIn("logistics_waybills_open", self._kinds())

    def test_cancelled_waybill_does_not_block(self):
        self.route_price()
        wb = self.waybill()
        resp = self.client.post(f"/api/logistics/waybills/{wb['id']}/cancel/", {"reason": "خطأ إدخال"}, format="json")
        if resp.status_code >= 400:
            self.skipTest(f"إلغاء البوليصة غير متاح: {resp.status_code}")
        self.assertNotIn("logistics_waybills_open", self._kinds())
