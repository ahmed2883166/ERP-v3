"""بند ٦٣ — تقرير المالك بأرصدة اليوم متنكرة بتاريخ الفترة.

العيب: `owner_balances` (ومنها `owners_aging_report`) كان يقرأ مطالبات
وعهد ودفعات صاحب العربية من حقول `amount_applied`/`amount_recovered`
الحالية، ويقدّمها بتاريخ فترة ماضية — فخصم النهارده يغيّر تقرير شهر مقفول.

الإصلاح: بتاريخ نهاية الفترة تُقرأ المستندات والمخصومات حتى ذلك التاريخ
من صفوف SettlementDeduction على تسويات مرحّلة. وبلا تاريخ نهاية، النتيجة
زي ما كانت بالحرف (حالة اليوم).
"""

import datetime
from decimal import Decimal

from logistics.models import (
    DriverCustody,
    OwnerAdvance,
    OwnerClaim,
    OwnerSettlement,
    SettlementDeduction,
    Waybill,
)
from logistics.services import logistics_reports, owners_aging_report
from partners.models import Customer, Supplier

from .tests import LogisticsBase


class OwnerBalancesAsOfTests(LogisticsBase):
    def setUp(self):
        super().setUp()
        self.supplier = Supplier.objects.get(pk=self.owner.pk)
        self.customer = Customer.objects.get(pk=self.shipper.pk)
        self.past = self.today - datetime.timedelta(days=60)
        self.period_end = self.today - datetime.timedelta(days=30)

    def _waybill(self):
        return Waybill.objects.create(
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
        )

    def _custody(self, amount="1000"):
        return DriverCustody.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.supplier,
            driver_id=self.driver["id"],
            treasury_account=self.treasury,
            amount=Decimal(amount),
            custody_date=self.past,
        )

    def _advance(self, amount="700"):
        return OwnerAdvance.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.supplier,
            amount=Decimal(amount),
            advance_date=self.past,
            treasury_account=self.treasury,
            status=OwnerAdvance.Status.OPEN,
        )

    def _claim(self, amount="500"):
        return OwnerClaim.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.supplier,
            kind=OwnerClaim.Kind.SHORTAGE,
            amount=Decimal(amount),
            reason="عجز حمولة موثق بمحضر",
            claim_date=self.past,
            deduction_source=OwnerClaim.Source.SETTLEMENT,
            status=OwnerClaim.Status.APPROVED,
        )

    def _settle_today(self, *, claim=None, custody=None, advance=None, amount="200"):
        """تسوية اليوم اللي بتخصم من المستندات — الحالة اللي بتغيّر الماضي."""
        settlement = OwnerSettlement.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.supplier,
            settlement_date=self.today,
            status=OwnerSettlement.Status.POSTED,
        )
        SettlementDeduction.objects.create(
            settlement=settlement,
            kind="CLAIM" if claim else ("CUSTODY" if custody else "ADVANCE"),
            claim=claim,
            custody=custody,
            advance=advance,
            amount=Decimal(amount),
        )
        return settlement

    def _row(self, **kwargs):
        report = logistics_reports(self.company, **kwargs)
        return next(row for row in report["owner_balances"] if row["owner_id"] == self.supplier.pk)

    def test_custody_deduction_today_does_not_change_a_past_period(self):
        custody = self._custody("1000")
        custody.amount_recovered = Decimal("200")
        custody.save(update_fields=["amount_recovered"])
        self._settle_today(custody=custody)

        past = self._row(date_to=self.period_end)
        self.assertEqual(Decimal(past["custody_remaining"]), Decimal("1000"))
        # بلا تاريخ: حالة اليوم زي ما كانت بالحرف.
        today = self._row()
        self.assertEqual(Decimal(today["custody_remaining"]), Decimal("800"))

    def test_claim_deduction_today_does_not_change_a_past_period(self):
        claim = self._claim("500")
        claim.amount_applied = Decimal("200")
        claim.save(update_fields=["amount_applied"])
        self._settle_today(claim=claim)

        past = self._row(date_to=self.period_end)
        self.assertEqual(Decimal(past["claims_remaining"]), Decimal("500"))
        self.assertEqual(Decimal(self._row()["claims_remaining"]), Decimal("300"))

    def test_advance_recovery_today_does_not_change_a_past_period(self):
        advance = self._advance("700")
        advance.amount_recovered = Decimal("200")
        advance.save(update_fields=["amount_recovered"])
        self._settle_today(advance=advance)

        past = self._row(date_to=self.period_end)
        self.assertEqual(Decimal(past["advances_remaining"]), Decimal("700"))
        self.assertEqual(Decimal(self._row()["advances_remaining"]), Decimal("500"))

    def test_documents_after_the_period_are_not_counted(self):
        later_custody = self._custody("1000")
        later_custody.custody_date = self.today
        later_custody.save(update_fields=["custody_date"])
        past = self._row(date_to=self.period_end)
        self.assertEqual(Decimal(past["custody_remaining"]), Decimal("0"))
        self.assertEqual(Decimal(self._row()["custody_remaining"]), Decimal("1000"))

    def test_owner_custody_section_follows_the_same_period(self):
        custody = self._custody("1000")
        custody.amount_recovered = Decimal("400")
        custody.save(update_fields=["amount_recovered"])
        self._settle_today(custody=custody, amount="400")

        past = logistics_reports(self.company, date_to=self.period_end)
        today = logistics_reports(self.company)
        past_balances = {row["balance"] for row in past["driver_custody_balances"]}
        today_balances = {row["balance"] for row in today["driver_custody_balances"]}
        self.assertIn("1000.00", past_balances)
        self.assertIn("600.00", today_balances)

    def test_owners_aging_report_uses_the_same_as_of(self):
        custody = self._custody("1000")
        custody.amount_recovered = Decimal("200")
        custody.save(update_fields=["amount_recovered"])
        self._settle_today(custody=custody)

        report = owners_aging_report(self.company, date_to=self.period_end)
        row = next(r for r in report["rows"] if r["owner_id"] == self.supplier.pk)
        self.assertEqual(Decimal(row["custody"]), Decimal("1000"))
