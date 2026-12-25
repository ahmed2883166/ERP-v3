"""مراجعة مستقلة لبند ٦٣ — مستندات قديمة بلا صفوف خصم مرحّلة."""

import datetime
from decimal import Decimal

from logistics.models import DriverCustody, OwnerClaim, OwnerClaimSettlement, OwnerSettlement, Waybill
from logistics.services import logistics_reports
from partners.models import Customer, Supplier

from .tests import LogisticsBase


class LegacyDocumentsAsOfTests(LogisticsBase):
    def setUp(self):
        super().setUp()
        self.supplier = Supplier.objects.get(pk=self.owner.pk)
        self.customer = Customer.objects.get(pk=self.shipper.pk)
        self.past = self.today - datetime.timedelta(days=60)
        self.period_end = self.today - datetime.timedelta(days=30)

    def _row(self, **kwargs):
        report = logistics_reports(self.company, **kwargs)
        return next(row for row in report["owner_balances"] if row["owner_id"] == self.supplier.pk)

    def test_legacy_settled_claim_without_deduction_rows_is_not_open_in_a_past_period(self):
        OwnerClaim.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.supplier,
            kind=OwnerClaim.Kind.SHORTAGE,
            amount=Decimal("500"),
            amount_applied=Decimal("500"),
            reason="عجز قديم مسوّى قبل وجود صفوف الخصم",
            claim_date=self.past,
            deduction_source=OwnerClaim.Source.SETTLEMENT,
            status=OwnerClaim.Status.SETTLED,
        )
        self.assertEqual(Decimal(self._row(date_to=self.period_end)["claims_remaining"]), Decimal("0"))

    def test_legacy_custody_without_deduction_rows_uses_its_own_recovered_field(self):
        DriverCustody.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.supplier,
            driver_id=self.driver["id"],
            treasury_account=self.treasury,
            amount=Decimal("1000"),
            amount_recovered=Decimal("400"),
            custody_date=self.past,
        )
        self.assertEqual(Decimal(self._row(date_to=self.period_end)["custody_remaining"]), Decimal("600"))

    def test_legacy_settlement_without_lines_keeps_the_waybill_settled_in_a_past_period(self):
        settlement = OwnerSettlement.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.supplier,
            settlement_date=self.past,
            status=OwnerSettlement.Status.POSTED,
        )
        Waybill.objects.create(
            company=self.company,
            branch=self.branch,
            shipper=self.customer,
            owner=self.supplier,
            origin="القاهرة",
            destination="طنطا",
            pickup_date=self.past,
            status=Waybill.Status.DELIVERED,
            client_price=Decimal("1000"),
            owner_price=Decimal("900"),
            settlement=settlement,
        )
        self.assertEqual(Decimal(self._row(date_to=self.period_end)["unsettled_entitlement"]), Decimal("0"))

    def test_claim_settled_by_a_document_is_open_before_its_settlement_date(self):
        """مطالبة بلا صفوف خصم لكن لها مستند تسوية: التاريخ من المستند نفسه."""
        claim = OwnerClaim.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.supplier,
            kind=OwnerClaim.Kind.SHORTAGE,
            amount=Decimal("500"),
            amount_applied=Decimal("500"),
            reason="عجز اتسوّى بمستند تسوية بلا صفوف خصم",
            claim_date=self.today - datetime.timedelta(days=90),
            deduction_source=OwnerClaim.Source.SETTLEMENT,
            status=OwnerClaim.Status.SETTLED,
        )
        OwnerClaimSettlement.objects.create(
            company=self.company,
            branch=self.branch,
            claim=claim,
            owner=self.supplier,
            method=OwnerClaimSettlement.Method.DISCOUNT,
            amount=Decimal("500"),
            settlement_date=self.today - datetime.timedelta(days=60),
            status=OwnerClaimSettlement.Status.POSTED,
        )
        january = self.today - datetime.timedelta(days=75)
        april = self.today - datetime.timedelta(days=30)
        self.assertEqual(Decimal(self._row(date_to=january)["claims_remaining"]), Decimal("500"))
        self.assertEqual(Decimal(self._row(date_to=april)["claims_remaining"]), Decimal("0"))
