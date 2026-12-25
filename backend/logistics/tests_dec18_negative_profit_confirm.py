"""الربح السالب في البوليصة يحتاج تأكيدًا صريحًا (L-026 — جزء الربح)."""

from audit.models import AuditLog

from .models import Waybill
from .tests import LogisticsBase


class NegativeProfitConfirmationTests(LogisticsBase):
    def _waybill(self, client_price="8000", owner_price="9000"):
        return self.waybill(client_price=client_price, owner_price=owner_price)

    def _to_transit(self, waybill_id):
        for action in ("confirm", "start-transit"):
            resp = self.client.post(f"/api/logistics/waybills/{waybill_id}/{action}/", {}, format="json")
            self.assertEqual(resp.status_code, 200, resp.content)

    def test_negative_profit_delivery_needs_explicit_confirmation(self):
        waybill = self._waybill()
        self._to_transit(waybill["id"])
        resp = self.client.post(f"/api/logistics/waybills/{waybill['id']}/deliver/", {}, format="json")
        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertEqual(resp.data["code"], "negative_profit_confirmation_required")
        self.assertIn("ربح سالب", str(resp.data["detail"]))
        row = Waybill.objects.get(pk=waybill["id"])
        self.assertEqual(row.status, Waybill.Status.IN_TRANSIT)
        self.assertIsNone(row.delivered_at)

    def test_confirmed_negative_profit_is_delivered_and_logged(self):
        waybill = self._waybill()
        self._to_transit(waybill["id"])
        resp = self.client.post(
            f"/api/logistics/waybills/{waybill['id']}/deliver/",
            {"confirm_negative_profit": True},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        row = Waybill.objects.get(pk=waybill["id"])
        self.assertEqual(row.status, Waybill.Status.DELIVERED)
        log = AuditLog.objects.filter(action="confirm_negative_profit", resource_type="waybill").latest("id")
        self.assertEqual(log.details["profit"], "-1000.00")

    def test_non_truthy_confirmation_values_do_not_confirm(self):
        # «false» و«0» قيم غير فاضية — لا يجوز أن تعني تأكيدًا.
        for raw in ("false", "0", "no", ""):
            waybill = self._waybill()
            self._to_transit(waybill["id"])
            resp = self.client.post(
                f"/api/logistics/waybills/{waybill['id']}/deliver/",
                {"confirm_negative_profit": raw},
                format="json",
                HTTP_X_CONFIRM_NEGATIVE_PROFIT=raw,
            )
            self.assertEqual(resp.status_code, 409, f"{raw!r}: {resp.content}")
            self.assertEqual(resp.data["code"], "negative_profit_confirmation_required")

    def test_positive_profit_delivers_without_confirmation(self):
        waybill = self._waybill(client_price="12000", owner_price="9000")
        data = self.deliver(waybill["id"])
        self.assertEqual(data["status"], Waybill.Status.DELIVERED)
        self.assertFalse(AuditLog.objects.filter(action="confirm_negative_profit").exists())
