"""بند ١٢ (مسح الموديولات): حارس حركة المخزون يقارن تاريخ الحركة لا تاريخ الصف.

الحارس كان يقارن `created_at` وحده. صف حركة أُنشئ قبل الترحيل لكن تاريخه
الفعلي بعده كان يمرّ (عكس يغيّر تكلفة مخزون تحرّك فعلًا)، وصف أُنشئ متأخرًا
عن حركة سابقة كان يحبس العكس بلا سبب.
"""

import datetime
from decimal import Decimal

from core.clock import local_date
from retail.costing import consume_stock
from retail.models import StockMovement

from .models import LandedCostDocument
from .tests import LandedCostTests


class LandedReversalMovementDateTests(LandedCostTests):
    def _posted_landed(self, amount="100"):
        inv = self._posted_invoice(qty="10")
        doc = self._create_landed(inv.pk, amount=amount)
        resp = self.client.post(f"/api/procurement/landed-costs/{doc['id']}/post/")
        self.assertEqual(resp.status_code, 200, resp.content)
        return doc

    def _movement(self):
        consume_stock(
            company=self.company,
            branch=self.branch,
            product=self.product,
            quantity=Decimal("1"),
            source_type="test",
            source_id="12",
        )
        return StockMovement.objects.filter(source_type="test", source_id="12").first()

    def test_movement_dated_after_posting_blocks_reversal_even_if_row_is_older(self):
        doc = self._posted_landed()
        posted_at = LandedCostDocument.objects.get(pk=doc["id"]).posted_at
        movement = self._movement()
        StockMovement.objects.filter(pk=movement.pk).update(
            created_at=posted_at - datetime.timedelta(days=1),
            # التاريخ المحلي لا UTC: posted_at مخزّن UTC، و`.date()` عليه
            # بعد العاشرة مساءً محليًا يعطي يومًا سابقًا فيسقط الاختبار.
            movement_date=local_date(posted_at) + datetime.timedelta(days=1),
        )
        resp = self.client.post(f"/api/procurement/landed-costs/{doc['id']}/reverse/")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_movement_dated_before_posting_allows_reversal_even_if_row_is_newer(self):
        doc = self._posted_landed()
        posted_at = LandedCostDocument.objects.get(pk=doc["id"]).posted_at
        movement = self._movement()
        StockMovement.objects.filter(pk=movement.pk).update(
            created_at=posted_at + datetime.timedelta(days=1),
            movement_date=local_date(posted_at) - datetime.timedelta(days=1),
        )
        resp = self.client.post(f"/api/procurement/landed-costs/{doc['id']}/reverse/")
        self.assertEqual(resp.status_code, 200, resp.content)
