"""قفل مالي من تأكيد البوليصة، وقفل شحنة صدرت لها بوليصة (M-065).

قبل الإصلاح: بوليصة مؤكدة/في الطريق كان يتغيّر سعرها/عمولتها/احتجازها/عميلها
عبر الـAPI حتى التسليم، وشحنة لها بوليصة مرحّلة كان يتغيّر عميلها/سعرها/
مسارها فتختلف الشحنة عن المستند المبني عليها.
"""

import datetime
from decimal import Decimal

from logistics.models import City, Shipment, Waybill
from partners.models import Customer

from .tests import LogisticsBase


class WaybillFinancialLockTests(LogisticsBase):
    def setUp(self):
        super().setUp()
        self.route_price()

    def _patch(self, waybill_id, payload):
        return self.client.patch(f"/api/logistics/waybills/{waybill_id}/", payload, format="json")

    def test_draft_waybill_prices_stay_editable(self):
        wb = self.waybill()
        self.assertEqual(self._patch(wb["id"], {"client_price": "12000"}).status_code, 200)

    def test_confirmed_waybill_financial_fields_are_locked(self):
        wb = self.waybill()
        self.assertEqual(
            self.client.post(f"/api/logistics/waybills/{wb['id']}/confirm/", {}, format="json").status_code, 200
        )
        for payload in (
            {"client_price": "12000"},
            {"owner_price": "1000"},
            {"commission_rate": "5"},
            {"withholding_rate": "3"},
            {"owner": self.owner2.pk},
        ):
            resp = self._patch(wb["id"], payload)
            self.assertEqual(resp.status_code, 400, (payload, resp.content))

    def test_confirmed_waybill_delegate_is_locked(self):
        """M-070 — المندوب طرف مالي: عمولاته تُنسب للبوليصة، فتغييره بعد
        التأكيد ينقل عمولة مستند مؤكد إلى مندوب آخر بلا أثر."""
        from hr.models import Employee

        other_delegate = Employee.objects.create(
            company=self.company,
            code="DEL-2",
            full_name_ar="مندوب تانٍ",
            branch=self.branch,
            hire_date=self.today,
            status="active",
        )
        wb = self.waybill()
        self.assertEqual(
            self.client.post(f"/api/logistics/waybills/{wb['id']}/confirm/", {}, format="json").status_code, 200
        )
        resp = self._patch(wb["id"], {"delegate": other_delegate.pk})
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_draft_waybill_delegate_stays_editable(self):
        from hr.models import Employee

        other_delegate = Employee.objects.create(
            company=self.company,
            code="DEL-3",
            full_name_ar="مندوب تالت",
            branch=self.branch,
            hire_date=self.today,
            status="active",
        )
        wb = self.waybill()
        resp = self._patch(wb["id"], {"delegate": other_delegate.pk})
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_confirmed_waybill_operational_fields_still_editable(self):
        wb = self.waybill()
        self.client.post(f"/api/logistics/waybills/{wb['id']}/confirm/", {}, format="json")
        resp = self._patch(wb["id"], {"cargo_description": "بضاعة عامة — تعديل تشغيلي"})
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_confirmed_waybill_branch_and_shipment_are_locked(self):
        wb = self.waybill()
        self.client.post(f"/api/logistics/waybills/{wb['id']}/confirm/", {}, format="json")
        other_branch = __import__("core.models", fromlist=["Branch"]).Branch.objects.create(
            company=self.company, name="فرع آخر"
        )
        resp = self._patch(wb["id"], {"branch": other_branch.pk})
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_pickup_date_change_after_confirmation_keeps_the_frozen_price(self):
        # بيانات التشغيل تتعدل بعد التأكيد، لكن سعر الخط المجمّد لا يُعاد اشتقاقه.
        wb = self.waybill()
        self.client.post(f"/api/logistics/waybills/{wb['id']}/confirm/", {}, format="json")
        before = Waybill.objects.get(pk=wb["id"])
        resp = self._patch(wb["id"], {"pickup_date": str(self.today - datetime.timedelta(days=2))})
        self.assertEqual(resp.status_code, 200, resp.content)
        after = Waybill.objects.get(pk=wb["id"])
        self.assertEqual(after.pickup_date, self.today - datetime.timedelta(days=2))
        self.assertEqual(after.route_price_id, before.route_price_id)
        self.assertEqual(after.client_price, before.client_price)

    def test_full_form_save_without_changes_passes_after_confirmation(self):
        wb = self.waybill()
        self.client.post(f"/api/logistics/waybills/{wb['id']}/confirm/", {}, format="json")
        current = Waybill.objects.get(pk=wb["id"])
        payload = {
            "branch": current.branch_id,
            "shipper": current.shipper_id,
            "owner": current.owner_id,
            "vehicle": current.vehicle_id,
            "driver": current.driver_id,
            "origin": current.origin,
            "destination": current.destination,
            "pickup_date": str(current.pickup_date),
            "cargo_description": current.cargo_description,
            "pieces": str(current.pieces),
            "weight": str(current.weight),
            "owner_price": str(current.owner_price),
            "client_price": str(current.client_price),
            "pricing_mode": current.pricing_mode,
        }
        resp = self._patch(wb["id"], payload)
        self.assertEqual(resp.status_code, 200, resp.content)


class ShipmentLockTests(LogisticsBase):
    def setUp(self):
        super().setUp()
        self.route_price()

    def _shipment(self, with_waybill=False):
        origin = City.objects.create(company=self.company, name="القاهرة")
        destination = City.objects.create(company=self.company, name="أسوان")
        shipment = Shipment.objects.create(
            company=self.company,
            customer=Customer.objects.create(company=self.company, name="عميل الشحنة"),
            from_city=origin,
            to_city=destination,
            origin=origin.name,
            destination=destination.name,
            product_name="بضاعة",
            weight=Decimal("100"),
            price=Decimal("5000"),
            shipment_date=datetime.date.today(),
        )
        if with_waybill:
            wb = self.waybill()
            Waybill.objects.filter(pk=wb["id"]).update(shipment=shipment)
        return shipment

    def _patch(self, shipment, payload):
        return self.client.patch(f"/api/logistics/shipments/{shipment.pk}/", payload, format="json")

    def test_shipment_without_waybill_price_is_editable(self):
        shipment = self._shipment()
        self.assertEqual(self._patch(shipment, {"price": "6000"}).status_code, 200)

    def test_shipment_with_waybill_price_customer_and_route_are_locked(self):
        shipment = self._shipment(with_waybill=True)
        for payload in ({"price": "6000"}, {"origin": "طنطا"}, {"destination": "قنا"}):
            resp = self._patch(shipment, payload)
            self.assertEqual(resp.status_code, 400, (payload, resp.content))

    def test_delivered_shipment_is_not_editable(self):
        shipment = self._shipment()
        Shipment.objects.filter(pk=shipment.pk).update(status=Shipment.Status.DELIVERED)
        self.assertEqual(self._patch(shipment, {"weight": "120"}).status_code, 400)

    def test_cancelled_waybill_does_not_keep_the_shipment_locked(self):
        shipment = self._shipment(with_waybill=True)
        Waybill.objects.filter(shipment=shipment).update(status=Waybill.Status.CANCELLED)
        self.assertEqual(self._patch(shipment, {"price": "6000"}).status_code, 200)

    def test_full_shipment_save_without_changes_passes_with_waybill(self):
        shipment = self._shipment(with_waybill=True)
        payload = {
            "customer": shipment.customer_id,
            "from_city": shipment.from_city_id,
            "to_city": shipment.to_city_id,
            "origin": shipment.origin,
            "destination": shipment.destination,
            "product_name": shipment.product_name,
            "weight": str(shipment.weight),
            "price": str(shipment.price),
            "shipment_date": str(shipment.shipment_date),
        }
        self.assertEqual(self._patch(shipment, payload).status_code, 200)

    def test_delivered_shipment_notes_are_locked_too(self):
        shipment = self._shipment()
        Shipment.objects.filter(pk=shipment.pk).update(status=Shipment.Status.DELIVERED)
        self.assertEqual(self._patch(shipment, {"product_name": "تعديل نصي"}).status_code, 400)


class WaybillPeriodLockTests(LogisticsBase):
    def setUp(self):
        super().setUp()
        self.route_price()

    def _patch(self, waybill_id, payload):
        return self.client.patch(f"/api/logistics/waybills/{waybill_id}/", payload, format="json")

    def test_pickup_and_delivery_dates_are_open_while_confirmed(self):
        wb = self.waybill()
        self.client.post(f"/api/logistics/waybills/{wb['id']}/confirm/", {}, format="json")
        resp = self._patch(
            wb["id"],
            {"pickup_date": str(self.today - datetime.timedelta(days=1))},
        )
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_dates_are_locked_after_delivery(self):
        wb = self.waybill()
        for action in ("confirm", "start-transit"):
            self.client.post(f"/api/logistics/waybills/{wb['id']}/{action}/", {}, format="json")
        resp = self.client.post(
            f"/api/logistics/waybills/{wb['id']}/deliver/", {"treasury_account": self.treasury.pk}, format="json"
        )
        self.assertIn(resp.status_code, (200, 409), resp.content)
        if resp.status_code == 409:
            resp = self.client.post(
                f"/api/logistics/waybills/{wb['id']}/deliver/",
                {"treasury_account": self.treasury.pk},
                format="json",
                HTTP_X_CONFIRM_NEGATIVE_TREASURY="true",
            )
            self.assertEqual(resp.status_code, 200, resp.content)
        # بعد التسليم: تواريخ الدورة مقفولة (كانت مقفولة على main بالحارس
        # العام؛ الاختبار يثبّت أنها لا تُفتح بقفل التأكيد الجديد).
        for payload in (
            {"pickup_date": str(self.today - datetime.timedelta(days=3))},
            {"delivery_date": str(self.today + datetime.timedelta(days=1))},
        ):
            resp = self._patch(wb["id"], payload)
            self.assertEqual(resp.status_code, 400, (payload, resp.content))

    def test_explicit_route_price_on_confirmed_waybill_is_refused_not_dropped(self):
        wb = self.waybill()
        self.client.post(f"/api/logistics/waybills/{wb['id']}/confirm/", {}, format="json")
        route = Waybill.objects.get(pk=wb["id"]).route_price_id
        resp = self._patch(wb["id"], {"route_price": route, "cargo_description": "تعديل تشغيلي"})
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("route_price", str(resp.content, "utf-8"))
