"""عضوية صاحب العربية والتجميد ونسبة العمولة على الطرف — قرار ٢ يناير ٢٠٢٧.

القرار الذي يُحمى هنا:
- تاريخ التجميد **سقف**: لا بوليصة ولا استمارة صرف بتاريخ لاحق له، وما قبله
  يبقى مستحقًا يُصفّى بالعضوية العادية.
- نسبة العمولة على صاحب العربية بنوع عضويته (عضو/غير عضو)، وتُنسخ على
  البوليصة وقت الحفظ، فلا يغيّر تعديل النسبة لاحقًا مستندًا صادرًا.
"""

import datetime
from decimal import Decimal

from .models import OwnerProfile, Waybill
from .services import assert_owner_not_frozen, owner_profile_for
from .tests import LogisticsBase


class MembershipAndFreezeTests(LogisticsBase):
    def setUp(self):
        super().setUp()
        self.profile = OwnerProfile.objects.create(
            company=self.company,
            owner=self.owner,
            membership_type=OwnerProfile.Membership.MEMBER,
            membership_number="M-100",
            membership_date=self.today - datetime.timedelta(days=365),
            member_commission_rate=Decimal("7.5"),
            non_member_commission_rate=Decimal("10"),
        )

    def _payload(self, **overrides):
        payload = {
            "branch": self.branch.pk,
            "shipper": self.shipper.pk,
            "owner": self.owner.pk,
            "vehicle": self.vehicle["id"],
            "driver": self.driver["id"],
            "origin": "القاهرة",
            "destination": "الإسكندرية",
            "pickup_date": str(self.today),
            "cargo_description": "بضاعة عامة",
            "pieces": "10",
            "weight": "5000",
            "owner_price": "9000",
            "pricing_mode": "SPREAD",
        }
        payload.update(overrides)
        return payload

    def test_member_commission_rate_is_applied_automatically(self):
        wb = self.waybill(pricing_mode="COMMISSION", owner_price="10000", client_price="10000")
        self.assertEqual(Decimal(str(wb["commission_rate"])), Decimal("7.50"))
        self.assertEqual(Waybill.objects.get(pk=wb["id"]).commission_rate, Decimal("7.50"))

    def test_non_member_rate_is_used_for_non_member_owner(self):
        self.profile.membership_type = OwnerProfile.Membership.NON_MEMBER
        self.profile.save(update_fields=["membership_type"])
        wb = self.waybill(pricing_mode="COMMISSION", owner_price="10000", client_price="10000")
        self.assertEqual(Decimal(str(wb["commission_rate"])), Decimal("10.00"))

    def test_explicit_rate_from_the_screen_wins(self):
        wb = self.waybill(pricing_mode="COMMISSION", owner_price="10000", client_price="10000", commission_rate="4.25")
        self.assertEqual(Decimal(str(wb["commission_rate"])), Decimal("4.25"))

    def test_rate_is_snapshotted_and_later_change_does_not_touch_the_waybill(self):
        wb = self.waybill(pricing_mode="COMMISSION", owner_price="10000", client_price="10000")
        self.profile.member_commission_rate = Decimal("3")
        self.profile.save(update_fields=["member_commission_rate"])
        waybill = Waybill.objects.get(pk=wb["id"])
        self.assertEqual(waybill.commission_rate, Decimal("7.50"))
        self.assertEqual(waybill.commission_amount, Decimal("750.00"))

    def test_frozen_owner_is_rejected_at_waybill_entry(self):
        self.profile.freeze_date = self.today - datetime.timedelta(days=1)
        self.profile.save(update_fields=["freeze_date"])
        resp = self.client.post("/api/logistics/waybills/", self._payload(), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("متجمّدة", str(resp.json()))
        self.assertFalse(Waybill.objects.filter(owner=self.owner).exists())

    def test_waybill_dated_on_or_before_freeze_date_is_allowed(self):
        self.profile.freeze_date = self.today
        self.profile.save(update_fields=["freeze_date"])
        resp = self.client.post("/api/logistics/waybills/", self._payload(), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_settlement_guard_rejects_a_document_after_the_freeze(self):
        self.profile.freeze_date = self.today - datetime.timedelta(days=10)
        self.profile.save(update_fields=["freeze_date"])
        with self.assertRaisesMessage(ValueError, "متجمّدة"):
            assert_owner_not_frozen(self.company, self.owner, self.today, document="استمارة صرف")
        # وما قبل السقف يمر: المستحقات القديمة تُصفّى عادي.
        assert_owner_not_frozen(self.company, self.owner, self.profile.freeze_date, document="استمارة صرف")

    def test_profile_api_exposes_membership_and_effective_rate(self):
        resp = self.client.get(f"/api/logistics/owner-profiles/{self.profile.pk}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["membership_type"], "MEMBER")
        self.assertEqual(resp.data["membership_number"], "M-100")
        self.assertEqual(Decimal(str(resp.data["effective_commission_rate"])), Decimal("7.5"))

    def test_profile_rejects_rate_above_hundred(self):
        resp = self.client.patch(
            f"/api/logistics/owner-profiles/{self.profile.pk}/",
            {"member_commission_rate": "150"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_owner_without_profile_keeps_old_behaviour(self):
        """صاحب عربية بلا ملف عضوية: لا نسبة تُفرض، والحساب القديم كما هو."""
        self.assertIsNone(owner_profile_for(self.company, self.owner2))
        wb = self.waybill(owner=self.owner2.pk, vehicle=None, driver=None, owner_price="9000")
        self.assertEqual(Waybill.objects.get(pk=wb["id"]).commission_rate, Decimal("0"))


class WaybillOwnerFromPlateTests(LogisticsBase):
    """قرار ٢ يناير: البوليصة تُدخل برقم اللوحة، وصاحب العربية يُقرأ منها.

    حقل صاحب العربية اتشال من الفورم: المستخدم يكتب رقم السيارة، فيظهر صاحبها
    تلقائيًا. ولو اللوحة مش مربوطة بصاحب، الحفظ يُرفض برسالة واضحة.
    """

    def _payload(self, **overrides):
        payload = {
            "branch": self.branch.pk,
            "shipper": self.shipper.pk,
            "vehicle": self.vehicle["id"],
            "origin": "القاهرة",
            "destination": "الإسكندرية",
            "pickup_date": str(self.today),
            "cargo_description": "بضاعة عامة",
            "pieces": "10",
            "weight": "5000",
            "owner_price": "9000",
            "pricing_mode": "SPREAD",
        }
        payload.update(overrides)
        return payload

    def test_waybill_saves_without_typing_the_owner(self):
        resp = self.client.post("/api/logistics/waybills/", self._payload(), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        waybill = Waybill.objects.get(pk=resp.data["id"])
        self.assertEqual(waybill.owner_id, self.owner.pk)
        self.assertEqual(waybill.vehicle_id, int(self.vehicle["id"]))

    def test_plate_without_owner_is_rejected(self):
        from .models import Vehicle

        orphan = Vehicle.objects.create(
            company=self.company, branch=self.branch, plate_number="ب لا 0000", vehicle_type="تريلا"
        )
        resp = self.client.post("/api/logistics/waybills/", self._payload(vehicle=orphan.pk), format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مش مربوطة بصاحب", str(resp.json()))
        self.assertFalse(Waybill.objects.filter(vehicle=orphan).exists())


class CustodyNeedsDriverTests(LogisticsBase):
    """قرار ٢ يناير (أ): البوليصة بلا سائق، والعهدة هي المكان الوحيد اللي
    بيسأل عن السائق — فمفيش حقل سائق في البوليصة، ومفيش عهدة بلا سائق."""

    def test_waybill_saves_without_a_driver(self):
        payload = {
            "branch": self.branch.pk,
            "shipper": self.shipper.pk,
            "vehicle": self.vehicle["id"],
            "origin": "القاهرة",
            "destination": "الإسكندرية",
            "pickup_date": str(self.today),
            "cargo_description": "بضاعة عامة",
            "pieces": "10",
            "weight": "5000",
            "owner_price": "9000",
            "pricing_mode": "SPREAD",
        }
        resp = self.client.post("/api/logistics/waybills/", payload, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertIsNone(Waybill.objects.get(pk=resp.data["id"]).driver_id)

    def test_custody_requires_a_driver(self):
        wb = self.waybill()
        resp = self.client.post(
            "/api/logistics/driver-custodies/",
            {"waybill": wb["id"], "amount": "500", "custody_date": str(self.today)},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("السائق", str(resp.json()))
