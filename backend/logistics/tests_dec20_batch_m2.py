"""دفعة النقل المتوسطة الثانية — بنود ٦١ · ١٩٣ (و١٩٢ مغطى في باتش ٢٣٠).

٦١: مسودات دفعات أصحاب العربيات ومطالباتهم داخل السنة كانت تتعلق بلا
    مانع إقفال ولا قائمة تحذير، فتُرحَّل بعد الإقفال فيرفضها حارس الفترة
    المقفلة. صار لها مانعان صريحان في فحص ما قبل الإقفال.
١٩٣: رحلة ملغاة/مخططة كانت تُحسب ربحًا (٤٠٬٠٠٠) من رقم إيراد على مستندها
    بلا إيراد دفتري. الإيراد صار لرحلات مكتملة فقط، في جدول الرحلات
    وجدول العربيات معًا حتى لا يختلف المجموعان.
"""

import datetime
from decimal import Decimal

from accounting.closing import pre_close_check
from core.models import FiscalYear
from logistics.models import OwnerAdvance, OwnerClaim, Trip
from logistics.services import trip_profitability_report
from partners.models import Supplier

from .tests import LogisticsBase


class TripRevenueBasisTests(LogisticsBase):
    def _trip(self, status, revenue="40000", day_offset=0):
        return Trip.objects.create(
            company=self.company,
            branch=self.branch,
            vehicle_id=self.vehicle["id"],
            driver_id=self.driver["id"],
            origin="القاهرة",
            destination="أسوان",
            trip_date=self.today - datetime.timedelta(days=day_offset),
            status=status,
            revenue=Decimal(revenue),
            distance_km=Decimal("900"),
        )

    def _report(self):
        return trip_profitability_report(self.company)

    def test_completed_trip_revenue_counts(self):
        self._trip(Trip.Status.COMPLETED)
        report = self._report()
        row = next(r for r in report["by_trip"] if r["status"] == Trip.Status.COMPLETED)
        self.assertEqual(Decimal(row["revenue"]), Decimal("40000"))
        self.assertEqual(Decimal(row["profit"]), Decimal("40000"))

    def test_planned_trip_has_no_revenue_and_no_profit(self):
        self._trip(Trip.Status.PLANNED)
        report = self._report()
        row = report["by_trip"][0]
        self.assertEqual(Decimal(row["trip_revenue_document"]), Decimal("40000"))
        self.assertEqual(Decimal(row["revenue"]), Decimal("0"))
        self.assertEqual(Decimal(row["profit"]), Decimal("0"))

    def test_cancelled_trip_has_no_revenue(self):
        self._trip(Trip.Status.CANCELLED)
        report = self._report()
        self.assertEqual(Decimal(report["by_trip"][0]["revenue"]), Decimal("0"))

    def test_vehicle_table_matches_trip_table(self):
        self._trip(Trip.Status.COMPLETED, day_offset=2)
        self._trip(Trip.Status.PLANNED, day_offset=1)
        self._trip(Trip.Status.CANCELLED)
        report = self._report()
        trips_total = sum(Decimal(row["revenue"]) for row in report["by_trip"])
        vehicles_total = sum(Decimal(row["revenue"]) for row in report["by_vehicle"])
        self.assertEqual(trips_total, Decimal("40000"))
        self.assertEqual(trips_total, vehicles_total)
        self.assertEqual(Decimal(report["totals"]["revenue"]), Decimal("40000"))


class DraftLogisticsDocumentClosingTests(LogisticsBase):
    def _fiscal_year(self):
        year = self.today.year
        return FiscalYear.objects.create(
            company=self.company,
            name=f"سنة {year}",
            start_date=datetime.date(year, 1, 1),
            end_date=datetime.date(year, 12, 31),
        )

    def _kinds(self, fy):
        return {blocker["kind"] for blocker in pre_close_check(self.company, fy)}

    def _draft_advance(self, **overrides):
        payload = {
            "company": self.company,
            "branch": self.branch,
            "owner": Supplier.objects.get(pk=self.owner.pk),
            "amount": Decimal("700"),
            "advance_date": self.today,
            "treasury_account": self.treasury,
            "status": OwnerAdvance.Status.DRAFT,
        }
        payload.update(overrides)
        return OwnerAdvance.objects.create(**payload)

    def _draft_claim(self, **overrides):
        payload = {
            "company": self.company,
            "branch": self.branch,
            "owner": Supplier.objects.get(pk=self.owner.pk),
            "kind": OwnerClaim.Kind.SHORTAGE,
            "amount": Decimal("500"),
            "reason": "عجز حمولة موثق بمحضر",
            "claim_date": self.today,
            "status": OwnerClaim.Status.DRAFT,
            "created_by": self.admin,
        }
        payload.update(overrides)
        return OwnerClaim.objects.create(**payload)

    def test_draft_owner_advance_blocks_close(self):
        fy = self._fiscal_year()
        self._draft_advance()
        self.assertIn("logistics_owner_advance_draft", self._kinds(fy))

    def test_draft_owner_claim_blocks_close(self):
        fy = self._fiscal_year()
        self._draft_claim()
        self.assertIn("logistics_owner_claim_draft", self._kinds(fy))

    def test_posted_advance_and_approved_claim_do_not_block(self):
        fy = self._fiscal_year()
        advance = self._draft_advance()
        OwnerAdvance.objects.filter(pk=advance.pk).update(status=OwnerAdvance.Status.OPEN)
        claim = self._draft_claim()
        OwnerClaim.objects.filter(pk=claim.pk).update(status=OwnerClaim.Status.APPROVED)
        kinds = self._kinds(fy)
        self.assertNotIn("logistics_owner_advance_draft", kinds)
        self.assertNotIn("logistics_owner_claim_draft", kinds)

    def test_draft_outside_the_year_does_not_block(self):
        fy = self._fiscal_year()
        outside = datetime.date(self.today.year - 2, 6, 1)
        self._draft_advance(advance_date=outside)
        self._draft_claim(claim_date=outside)
        kinds = self._kinds(fy)
        self.assertNotIn("logistics_owner_advance_draft", kinds)
        self.assertNotIn("logistics_owner_claim_draft", kinds)
