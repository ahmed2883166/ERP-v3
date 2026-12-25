"""BUG-L027: تأكيد الخزينة السالبة يجب أن يُقرأ من الطلب في كل مسارات الصرف.

مسار تسليم البوليصة كان يحوّل التأكيد إلى `bool(request.data.get(...))`
و`transition_waybill` افتراضيها False، فيسقط مسار الترويسة
(X-Confirm-Negative-Treasury) وحده — بينما كل مسارات الصرف التانية بتقرأه
من الوسيط.
"""

from decimal import Decimal

from .tests import LogisticsBase


class NegativeTreasuryConfirmOnDeliveryTests(LogisticsBase):
    def _empty_treasury(self):
        """خزينة برصيد صفر: أي صرف عليها يخليها سالبة."""
        from treasury.models import TreasuryAccount

        return TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="خزينة صفر",
            kind=TreasuryAccount.Kind.CASH,
            account=self.treasury.account,
            opening_balance=Decimal("0"),
            current_balance=Decimal("0"),
        )

    def _delivery_with_owner_expense(self):
        """بوليصة بمصروف على صاحب العربية دفعته الشركة — الصرف بيخرج من الخزينة."""
        self.route_price(price="10000")
        waybill = self.waybill()
        self.add_addition(
            waybill["id"],
            amount="500",
            bearer="OWNER",
            paid_by="USER",
            reimburse_to="NONE",
        )
        self.client.post(f"/api/logistics/waybills/{waybill['id']}/confirm/", {}, format="json")
        self.client.post(f"/api/logistics/waybills/{waybill['id']}/start-transit/", {}, format="json")
        return waybill["id"]

    def _deliver(self, waybill_id, **extra):
        return self.client.post(
            f"/api/logistics/waybills/{waybill_id}/deliver/",
            {"treasury_account": self._empty_treasury().pk},
            format="json",
            **extra,
        )

    def test_header_confirmation_is_honoured_on_delivery(self):
        waybill_id = self._delivery_with_owner_expense()
        resp = self._deliver(waybill_id, HTTP_X_CONFIRM_NEGATIVE_TREASURY="true")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "DELIVERED")

    def test_body_confirmation_still_works_on_delivery(self):
        waybill_id = self._delivery_with_owner_expense()
        resp = self.client.post(
            f"/api/logistics/waybills/{waybill_id}/deliver/",
            {"treasury_account": self._empty_treasury().pk, "confirm_negative_treasury": True},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_without_any_confirmation_delivery_is_refused(self):
        waybill_id = self._delivery_with_owner_expense()
        resp = self._deliver(waybill_id)
        self.assertEqual(resp.status_code, 409, resp.content)

    def test_text_false_in_body_is_not_a_confirmation(self):
        """النص "false" ليس تأكيدًا — bool("false") كانت تفتح الصرف السالب."""
        waybill_id = self._delivery_with_owner_expense()
        resp = self.client.post(
            f"/api/logistics/waybills/{waybill_id}/deliver/",
            {"treasury_account": self._empty_treasury().pk, "confirm_negative_treasury": "false"},
            format="json",
        )
        self.assertEqual(resp.status_code, 409, resp.content)

    def test_text_true_in_body_is_a_confirmation(self):
        waybill_id = self._delivery_with_owner_expense()
        resp = self.client.post(
            f"/api/logistics/waybills/{waybill_id}/deliver/",
            {"treasury_account": self._empty_treasury().pk, "confirm_negative_treasury": "true"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
