"""T-07 (منخفض): فصل التأمين عن الادخار + إلزام موعد الصرف.

قبل الإصلاح: النوعان يُحتجزان ويُصرفان على 2320 واحد، وrelease_month/day
حقلان لا يقرأهما أحد.
"""

import datetime
from decimal import Decimal

from partners.models import Supplier

from .models import InsuranceRelease, OwnerSettlement
from .services import insurance_balance, release_insurance

from .tests import LogisticsBase


class SplitInsuranceSavingsTests(LogisticsBase):
    def _settle_with(self, withholding_type):
        self.route_price(price="10000")
        resp = self.client.post(
            "/api/logistics/owner-agreements/",
            {
                "owner": self.owner.pk,
                "withholding_type": withholding_type,
                "withholding_rate": "5",
                "release_month": 12,
                "release_day": 31,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        wb = self.waybill()
        self.deliver(wb["id"])
        resp = self.client.post(
            "/api/logistics/owner-settlements/",
            {
                "branch": self.branch.pk,
                "owner": self.owner.pk,
                "waybill_ids": [wb["id"]],
                "settlement_date": str(self.today),
                "treasury_account": self.treasury.pk,
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def test_savings_goes_to_its_own_account(self):
        settlement = self._settle_with("SAVINGS")
        self.assertEqual(Decimal(settlement["withholding_total"]), Decimal("450.00"))
        self.assertEqual(self.gl("2321"), Decimal("-450.00"))
        self.assertEqual(self.gl("2320"), Decimal("0.00"))

    def test_insurance_goes_to_insurance_account(self):
        settlement = self._settle_with("INSURANCE")
        self.assertEqual(Decimal(settlement["withholding_total"]), Decimal("450.00"))
        self.assertEqual(self.gl("2320"), Decimal("-450.00"))
        self.assertEqual(self.gl("2321"), Decimal("0.00"))

    def test_balances_are_separate(self):
        self._settle_with("SAVINGS")
        owner = Supplier.objects.get(pk=self.owner.pk)
        self.assertEqual(insurance_balance(owner, self.company, kind=InsuranceRelease.Kind.SAVINGS), Decimal("450.00"))
        self.assertEqual(insurance_balance(owner, self.company, kind=InsuranceRelease.Kind.INSURANCE), Decimal("0.00"))

    def test_savings_release_uses_savings_account(self):
        self._settle_with("SAVINGS")
        owner = Supplier.objects.get(pk=self.owner.pk)
        release_insurance(
            company=self.company,
            branch=self.branch,
            owner=owner,
            amount=Decimal("450"),
            release_date=self.today,
            treasury_account=self.treasury,
            actor=self.admin,
            kind=InsuranceRelease.Kind.SAVINGS,
        )
        self.assertEqual(self.gl("2321"), Decimal("0.00"))
        self.assertEqual(self.gl("2320"), Decimal("0.00"))

    def test_insurance_release_cannot_take_savings_balance(self):
        self._settle_with("SAVINGS")
        owner = Supplier.objects.get(pk=self.owner.pk)
        with self.assertRaisesMessage(ValueError, "رصيد التأمين"):
            release_insurance(
                company=self.company,
                branch=self.branch,
                owner=owner,
                amount=Decimal("450"),
                release_date=self.today,
                treasury_account=self.treasury,
                actor=self.admin,
                kind=InsuranceRelease.Kind.INSURANCE,
            )


class EnforcedReleaseDateTests(LogisticsBase):
    def _settle_with_enforced_date(self):
        self.route_price(price="10000")
        resp = self.client.post(
            "/api/logistics/owner-agreements/",
            {
                "owner": self.owner.pk,
                "withholding_type": "INSURANCE",
                "withholding_rate": "5",
                "release_month": 12,
                "release_day": 31,
                "enforce_release_date": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        wb = self.waybill()
        self.deliver(wb["id"])
        resp = self.client.post(
            "/api/logistics/owner-settlements/",
            {
                "branch": self.branch.pk,
                "owner": self.owner.pk,
                "waybill_ids": [wb["id"]],
                "settlement_date": str(self.today),
                "treasury_account": self.treasury.pk,
                "confirm_negative_treasury": True,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return Supplier.objects.get(pk=self.owner.pk)

    def test_early_release_is_refused_with_the_agreed_date(self):
        owner = self._settle_with_enforced_date()
        if self.today >= datetime.date(self.today.year, 12, 31):
            self.skipTest("اليوم بعد الموعد المتفق عليه")
        with self.assertRaisesMessage(ValueError, "موعد صرف"):
            release_insurance(
                company=self.company,
                branch=self.branch,
                owner=owner,
                amount=Decimal("100"),
                release_date=self.today,
                treasury_account=self.treasury,
                actor=self.admin,
            )
        self.assertEqual(OwnerSettlement.objects.filter(owner=owner).count(), 1)
