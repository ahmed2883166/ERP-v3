"""صاحب العربية وعربياته، والبوليصة من شحنة (1:1).

القواعد المفحوصة:
- ملف تعريف صاحب العربية: بلد واحد له (من مصدر البلاد في النظام)، وعربياته
  تُقرأ من المركبات المسجَّلة بمالكها — لا قائمة مخزَّنة ولا حقل بلد مكرر.
- البوليصة من شحنة: الشحنة مصدر الشركة المشحون لها ومن/إلى والسعر؛ سعر
  صاحب العربية وحده يُدخَل في البوليصة.
- شحنة واحدة ← بوليصة واحدة: الثانية تُرفض 400 برسالة عربية.
- عربية لا تتبع صاحب العربية المختار تُرفض 400 برسالة عربية.
"""

from decimal import Decimal

from .models import OwnerProfile, Shipment, Vehicle, Waybill
from .tests import LogisticsBase


class OwnerProfileTests(LogisticsBase):
    def _profile(self, owner=None, **overrides):
        payload = {"owner": (owner or self.owner).pk, "country": "EG", "notes": ""}
        payload.update(overrides)
        return self.client.post("/api/logistics/owner-profiles/", payload, format="json")

    def test_profile_holds_country_once_and_lists_owner_vehicles(self):
        Vehicle.objects.create(
            company=self.company,
            owner=self.owner,
            branch=self.branch,
            plate_number="س ص ع 456",
            vehicle_type="نقل ثقيل",
            capacity_kg=Decimal("25000"),
        )
        Vehicle.objects.create(
            company=self.company,
            owner=self.owner2,
            branch=self.branch,
            plate_number="ط ك ل 789",
        )
        resp = self._profile()
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["country"], "EG")
        self.assertEqual(resp.data["country_display"], "مصر")
        # عربيتان لصاحب العربية (من إعداد الاختبار + الجديدة)، وعربية صاحب آخر لا تظهر
        plates = sorted(v["plate_number"] for v in resp.data["vehicles"])
        self.assertEqual(plates, ["أ ب ج 123", "س ص ع 456"])
        self.assertEqual(resp.data["vehicles_count"], 2)
        self.assertEqual(OwnerProfile.objects.filter(owner=self.owner).count(), 1)

    def test_one_profile_per_owner(self):
        self.assertEqual(self._profile().status_code, 201)
        resp = self._profile()
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("owner", resp.data)

    def test_country_options_come_from_the_system_country_source(self):
        resp = self.client.get("/api/logistics/owner-profiles/countries/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual([row["value"] for row in resp.data], ["EG", "SA"])
        self.assertEqual([row["label"] for row in resp.data], ["مصر", "السعودية"])

    def test_owner_from_another_company_is_rejected(self):
        from core.services import create_company_with_setup
        from partners.models import Supplier

        other = create_company_with_setup(name="شركة أخرى")
        stranger = Supplier.objects.create(company=other, name="صاحب عربية شركة أخرى")
        resp = self._profile(owner=stranger)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("owner", resp.data)


class WaybillFromShipmentTests(LogisticsBase):
    def _shipment(self, **overrides):
        values = {
            "company": self.company,
            "customer": self.shipper,
            "origin": "طنطا",
            "destination": "الإسكندرية",
            "price": Decimal("12000"),
            "weight": Decimal("18000"),
        }
        values.update(overrides)
        return Shipment.objects.create(**values)

    def _waybill(self, shipment, **overrides):
        payload = {
            "shipment": shipment.pk,
            "branch": self.branch.pk,
            "owner": self.owner.pk,
            "vehicle": self.vehicle["id"],
            "owner_price": "9000",
        }
        payload.update(overrides)
        return self.client.post("/api/logistics/waybills/", payload, format="json")

    def test_waybill_reads_shipper_route_and_price_from_shipment(self):
        shipment = self._shipment()
        resp = self._waybill(shipment)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["shipment"], shipment.pk)
        self.assertEqual(resp.data["shipper"], self.shipper.pk)
        self.assertEqual(resp.data["origin"], "طنطا")
        self.assertEqual(resp.data["destination"], "الإسكندرية")
        self.assertEqual(Decimal(resp.data["client_price"]), Decimal("12000"))
        self.assertEqual(Decimal(resp.data["weight"]), Decimal("18000"))
        self.assertEqual(Decimal(resp.data["owner_price"]), Decimal("9000"))
        self.assertEqual(resp.data["status"], Waybill.Status.DRAFT)

    def test_second_waybill_for_same_shipment_is_rejected(self):
        shipment = self._shipment()
        self.assertEqual(self._waybill(shipment).status_code, 201)
        resp = self._waybill(shipment)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("shipment", resp.data)
        self.assertIn("بوليصة واحدة لكل شحنة", str(resp.data["shipment"]))
        self.assertEqual(Waybill.objects.filter(shipment=shipment).count(), 1)

    def test_vehicle_of_another_owner_is_rejected(self):
        other_vehicle = Vehicle.objects.create(
            company=self.company,
            owner=self.owner2,
            branch=self.branch,
            plate_number="م ن هـ 111",
        )
        resp = self._waybill(self._shipment(), vehicle=other_vehicle.pk)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(str(resp.data["vehicle"][0]), "العربية تابعة لصاحب عربية آخر.")

    def test_shipment_price_cannot_be_overridden(self):
        resp = self._waybill(self._shipment(), client_price="5000")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("client_price", resp.data)

    def test_shipment_route_cannot_be_overridden(self):
        resp = self._waybill(self._shipment(), origin="القاهرة")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("origin", resp.data)

    def test_shipment_of_another_company_is_rejected(self):
        from core.services import create_company_with_setup
        from partners.models import Customer

        other = create_company_with_setup(name="شركة شحن أخرى")
        foreign = Shipment.objects.create(
            company=other,
            customer=Customer.objects.create(company=other, name="عميل شركة أخرى"),
            origin="جدة",
            destination="الرياض",
            price=Decimal("1000"),
        )
        resp = self._waybill(foreign)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("shipment", resp.data)

    def test_shipment_is_not_replaced_after_creation(self):
        first = self._shipment()
        second = self._shipment(origin="المنصورة")
        created = self._waybill(first)
        self.assertEqual(created.status_code, 201, created.content)
        resp = self.client.patch(
            f"/api/logistics/waybills/{created.data['id']}/", {"shipment": second.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("shipment", resp.data)

    def test_available_shipments_excludes_shipments_with_a_waybill(self):
        taken = self._shipment()
        free = self._shipment(origin="دمنهور")
        self.assertEqual(self._waybill(taken).status_code, 201)
        resp = self.client.get("/api/logistics/waybills/available-shipments/")
        self.assertEqual(resp.status_code, 200, resp.content)
        ids = [row["id"] for row in resp.data]
        self.assertIn(free.pk, ids)
        self.assertNotIn(taken.pk, ids)
        row = next(r for r in resp.data if r["id"] == free.pk)
        self.assertEqual(row["customer_name"], self.shipper.name)
        self.assertEqual(Decimal(row["price"]), Decimal("12000"))
