"""دفعة النقل المتوسطة الأولى — بنود ٦٠ · ٦٢ · ٦٤.

٦٠: تسليم بتاريخ مستقبلي كان يرحّل إيراد الشحنة وتكلفتها في سنة لم تبدأ
    بعد، فيظهر ربح شحنة لم تُسلَّم في تقرير سنة قادمة.
٦٢: عكس تسليم كان محبوسًا للأبد: الحارس يقرأ أول مطالبة على البوليصة
    بأي حالة، فمطالبة معكوسة تُقفل المسار إلى الأبد.
٦٤: مانع إقفال البوالص كان يقرأ بوالص كل الشركات، فتُمنع شركة من الإقفال
    بسبب بوليصة شركة أخرى.
"""

import datetime
from decimal import Decimal

from accounting.closing import pre_close_check
from core.models import FiscalYear
from accounting.services import seed_default_chart
from core.services import create_company_with_setup
from logistics.models import OwnerClaim, Waybill
from logistics.services import approve_claim, reverse_owner_claim
from modules.services import activate_activity, activate_core_modules
from partners.models import Customer, Supplier

from .tests import LogisticsBase


class FutureDeliveryDateTests(LogisticsBase):
    def _to_transit(self):
        self.route_price(price="10000")
        wb = self.waybill()
        for action in ("confirm", "start-transit"):
            resp = self.client.post(f"/api/logistics/waybills/{wb['id']}/{action}/", {}, format="json")
            self.assertEqual(resp.status_code, 200, resp.content)
        return wb

    def _deliver(self, waybill_id, delivery_date=None):
        payload = {"delivery_date": str(delivery_date)} if delivery_date else {}
        return self.client.post(f"/api/logistics/waybills/{waybill_id}/deliver/", payload, format="json")

    def test_delivery_with_future_date_is_refused(self):
        wb = self._to_transit()
        future = self.today + datetime.timedelta(days=1)
        resp = self._deliver(wb["id"], future)
        self.assertEqual(resp.status_code, 400, resp.content)
        row = Waybill.objects.get(pk=wb["id"])
        self.assertEqual(row.status, Waybill.Status.IN_TRANSIT)
        self.assertIsNone(row.delivery_date)
        # لا إيراد ولا تكلفة في سنة لم تبدأ.
        self.assertEqual(self.gl("4010"), Decimal("0.00"))
        self.assertEqual(self.gl("6100"), Decimal("0.00"))

    def test_delivery_dated_today_still_passes(self):
        wb = self._to_transit()
        resp = self._deliver(wb["id"], self.today)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Waybill.objects.get(pk=wb["id"]).delivery_date, self.today)
        self.assertEqual(self.gl("4010"), Decimal("-10000.00"))


class ReversedClaimDeliveryTests(LogisticsBase):
    def _delivered(self):
        self.route_price(price="10000")
        wb = self.waybill()
        self.deliver(wb["id"])
        return wb

    def _claim(self, waybill_id):
        return OwnerClaim.objects.create(
            company=self.company,
            branch=self.branch,
            waybill_id=waybill_id,
            owner=Supplier.objects.get(pk=self.owner.pk),
            kind=OwnerClaim.Kind.SHORTAGE,
            amount=Decimal("500"),
            reason="عجز حمولة موثق بمحضر",
            claim_date=self.today,
            deduction_source=OwnerClaim.Source.SETTLEMENT,
            created_by=self.admin,
        )

    def _reverse(self, waybill_id):
        return self.client.post(
            f"/api/logistics/waybills/{waybill_id}/reverse-delivery/",
            {"reason": "بوليصة مكررة — التسليم لم يقع"},
            format="json",
        )

    def test_reverse_delivery_allowed_after_claim_reversed(self):
        wb = self._delivered()
        claim = self._claim(wb["id"])
        approve_claim(claim.pk, company=self.company, actor=self.accountant)
        reverse_owner_claim(claim.pk, company=self.company, actor=self.admin)
        self.assertEqual(OwnerClaim.objects.get(pk=claim.pk).status, OwnerClaim.Status.REVERSED)
        resp = self._reverse(wb["id"])
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Waybill.objects.get(pk=wb["id"]).status, Waybill.Status.IN_TRANSIT)
        self.assertEqual(self.gl("4010"), Decimal("0.00"))

    def test_reverse_delivery_still_blocked_by_live_claim(self):
        wb = self._delivered()
        claim = self._claim(wb["id"])
        approve_claim(claim.pk, company=self.company, actor=self.accountant)
        resp = self._reverse(wb["id"])
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(Waybill.objects.get(pk=wb["id"]).status, Waybill.Status.DELIVERED)


class ClosingBlockerCompanyScopeTests(LogisticsBase):
    def _fiscal_year(self):
        year = self.today.year
        return FiscalYear.objects.create(
            company=self.company,
            name=f"سنة {year}",
            start_date=datetime.date(year, 1, 1),
            end_date=datetime.date(year, 12, 31),
        )

    def _other_company_open_waybill(self):
        other = create_company_with_setup(name="شركة نقل ثانية للاختبار")
        seed_default_chart(other)
        activate_core_modules(other)
        activate_activity(other, "logistics")
        branch = other.branches.filter(is_main=True).first()
        return Waybill.objects.create(
            company=other,
            branch=branch,
            shipper=Customer.objects.create(company=other, name="شاحن الشركة الثانية"),
            owner=Supplier.objects.create(company=other, name="صاحب عربية الشركة الثانية"),
            origin="القاهرة",
            destination="أسيوط",
            pickup_date=self.today,
            status=Waybill.Status.DRAFT,
        )

    def test_other_company_open_waybill_does_not_block_close(self):
        fy = self._fiscal_year()
        self._other_company_open_waybill()
        kinds = {blocker["kind"] for blocker in pre_close_check(self.company, fy)}
        self.assertNotIn("logistics_waybills_open", kinds)

    def test_own_open_waybill_still_blocks_close(self):
        fy = self._fiscal_year()
        self.route_price(price="10000")
        self.waybill()
        kinds = {blocker["kind"] for blocker in pre_close_check(self.company, fy)}
        self.assertIn("logistics_waybills_open", kinds)
