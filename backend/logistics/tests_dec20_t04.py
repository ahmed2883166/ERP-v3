"""T-04 (متوسط): لا مسار لعكس بوليصة سُلّمت بالخطأ.

التسليم يرحّل مستحق صاحب العربية والإيراد غير المفوتر (وربما خزينة
مصروفات دفعناها عنه). بلا عكس، تصحيح تسليم خاطئ يحتاج قيودًا يدوية تفصل
المستند عن الدفتر. هنا: عكس التسليم بقيد عكسي موثّق وسبب إلزامي، مع
حراس تمنع العكس فوق تسوية/مطالبة/عهدة مخصومة/فاتورة.
"""

from decimal import Decimal

from rest_framework.test import APIClient

from audit.models import AuditLog
from logistics.models import OwnerClaim, Waybill
from partners.models import Supplier

from .tests import LogisticsBase


class ReverseDeliveryTests(LogisticsBase):
    def _deliver(self, **waybill_overrides):
        self.route_price(price="10000")
        wb = self.waybill(**waybill_overrides)
        self.deliver(wb["id"])
        return wb

    def _reverse(self, waybill_id, reason="بوليصة مكررة — التسليم لم يقع"):
        return self.client.post(
            f"/api/logistics/waybills/{waybill_id}/reverse-delivery/",
            {"reason": reason},
            format="json",
        )

    def test_reverse_delivery_undoes_postings_and_restores_status(self):
        wb = self._deliver()
        # قبل العكس: تكلفة ومستحق وإيراد غير مفوتر ظاهرة.
        self.assertEqual(self.gl("6100"), Decimal("9000.00"))
        self.assertEqual(self.gl("2000"), Decimal("-9000.00"))
        self.assertEqual(self.gl("4010"), Decimal("-10000.00"))
        self.assertEqual(self.gl("1230"), Decimal("10000.00"))

        resp = self._reverse(wb["id"])
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], Waybill.Status.IN_TRANSIT)
        self.assertIsNone(resp.data["delivery_date"])

        # العكس ألغى أثر التسليم في الدفتر بالكامل (القيدان ظاهران ومعكوسان).
        self.assertEqual(self.gl("6100"), Decimal("0.00"))
        self.assertEqual(self.gl("2000"), Decimal("0.00"))
        self.assertEqual(self.gl("4010"), Decimal("0.00"))
        self.assertEqual(self.gl("1230"), Decimal("0.00"))
        row = Waybill.objects.get(pk=wb["id"])
        self.assertIsNone(row.owner_journal_id)
        self.assertIsNone(row.unbilled_revenue_journal_id)
        self.assertIsNone(row.delivered_at)

    def test_redelivery_after_reversal_posts_once(self):
        wb = self._deliver()
        self.assertEqual(self._reverse(wb["id"]).status_code, 200)
        resp = self.client.post(f"/api/logistics/waybills/{wb['id']}/deliver/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], Waybill.Status.DELIVERED)
        # الإيراد مرة واحدة لا مرتين: العكس ألغى الأول والثاني أُثبت وحده.
        self.assertEqual(self.gl("4010"), Decimal("-10000.00"))
        self.assertEqual(self.gl("6100"), Decimal("9000.00"))

    def test_reverse_delivery_requires_a_reason(self):
        wb = self._deliver()
        resp = self.client.post(f"/api/logistics/waybills/{wb['id']}/reverse-delivery/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(Waybill.objects.get(pk=wb["id"]).status, Waybill.Status.DELIVERED)

    def test_reverse_delivery_refused_for_undelivered_waybill(self):
        self.route_price(price="10000")
        wb = self.waybill()
        resp = self._reverse(wb["id"])
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_reverse_delivery_refused_with_open_claim(self):
        wb = self._deliver()
        OwnerClaim.objects.create(
            company=self.company,
            branch=self.branch,
            waybill_id=wb["id"],
            owner=Supplier.objects.get(pk=self.owner.pk),
            kind=OwnerClaim.Kind.SHORTAGE,
            amount=Decimal("500"),
            claim_date=self.today,
        )
        resp = self._reverse(wb["id"])
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(Waybill.objects.get(pk=wb["id"]).status, Waybill.Status.DELIVERED)

    def test_reverse_delivery_restores_treasury_for_extras_paid_by_us(self):
        self.route_price(price="10000")
        wb = self.waybill()
        # مصروف علينا دفعناه من الخزينة: يخرج عند التسليم ويجب أن يعود بالعكس.
        self.add_addition(
            wb["id"],
            kind="OVERNIGHT",
            description="مبيت",
            amount="300",
            bearer="OWNER",
            paid_by="USER",
            reimburse_to="NONE",
        )
        self.deliver(wb["id"], treasury_account=self.treasury.pk)
        self.treasury.refresh_from_db()
        balance_after_delivery = self.treasury.current_balance
        self.assertLess(balance_after_delivery, Decimal("100000"))

        resp = self._reverse(wb["id"])
        self.assertEqual(resp.status_code, 200, resp.content)
        self.treasury.refresh_from_db()
        self.assertEqual(self.treasury.current_balance, Decimal("100000.00"))

    def test_reverse_delivery_is_audited_with_reason(self):
        wb = self._deliver()
        reason = "بوليصة مكررة — الشحنة لم تتحرك"
        self.assertEqual(self._reverse(wb["id"], reason=reason).status_code, 200)
        log = AuditLog.objects.filter(
            company=self.company, action="reverse_delivery", resource_type="waybill", object_id=wb["id"]
        ).first()
        self.assertIsNotNone(log)
        self.assertEqual(log.details.get("reason"), reason)
        self.assertEqual(log.details.get("to_status"), Waybill.Status.IN_TRANSIT)
        self.assertTrue(log.details.get("reversed_journals"))
        self.assertEqual(log.details.get("cancelled_delivery_date"), str(self.today))


class ReverseDeliveryPermissionTests(LogisticsBase):
    def test_viewer_cannot_reverse_delivery(self):
        self.route_price(price="10000")
        wb = self.waybill()
        self.deliver(wb["id"])
        client = APIClient()
        client.force_authenticate(user=self.viewer)
        resp = client.post(
            f"/api/logistics/waybills/{wb['id']}/reverse-delivery/", {"reason": "خطأ تسليم"}, format="json"
        )
        self.assertEqual(resp.status_code, 403, resp.content)
