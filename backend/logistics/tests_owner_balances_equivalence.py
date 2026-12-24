"""أرصدة الأصحاب: المسار المجمّع يعطي نفس أرقام المسار القديم بالقرش.

المسار القديم كان يقرأ لكل صاحب: مطالباته وعهده ودفعاته، و«باقي المطالبة»
لكل مطالبة، ورصيد التأمين ورصيد الادخار (وكل رصيد يدور على التسويات
وسطورها والصرف والمطالبات) — ١٢ استعلامًا لكل صاحب. المجمّع يقرأ نفس
البيانات في عدد ثابت من الاستعلامات. هذا التست يقارن المخرجين رقمًا برقم
على تجهيز يغطي الفروع الحسّاسة: تسوية بسطور (تأمين + ادخار)، تسوية قديمة
بلا سطور، صرف النوعين، مطالبة تأمين، مطالبة بلا خصم، مطالبة لها «باقي»،
مسودة مستثناة، عهدة معكوسة، دفعة مسودة، وبوليصة بلا فاتورة.
"""

import datetime
from decimal import Decimal

from django.test.utils import CaptureQueriesContext
from django.db import connection

from partners.models import Supplier

from . import services as logistics_services
from .models import (
    Driver,
    DriverCustody,
    InsuranceRelease,
    OwnerAdvance,
    OwnerClaim,
    OwnerSettlement,
    OwnerSettlementLine,
    OwnerAgreement,
    Waybill,
)
from .services import logistics_reports
from .tests import LogisticsBase

D = Decimal


class OwnerBalancesEquivalenceTests(LogisticsBase):
    def setUp(self):
        super().setUp()
        today = datetime.date.today()
        driver = Driver.objects.get(pk=self.driver["id"])
        self.owner_a = self.owner
        self.owner_b = Supplier.objects.create(company=self.company, name="صاحب مقارنة ب")
        waybill_a = Waybill.objects.create(
            company=self.company,
            branch=self.branch,
            shipper=self.shipper,
            owner=self.owner_a,
            origin="طنطا",
            destination="القاهرة",
            pickup_date=today - datetime.timedelta(days=3),
            delivery_date=today - datetime.timedelta(days=2),
            client_price=D("1200"),
            owner_price=D("1000"),
            profit_amount=D("200"),
            status=Waybill.Status.DELIVERED,
            withholding_type=OwnerAgreement.WithholdingType.INSURANCE,
        )
        Waybill.objects.create(
            company=self.company,
            branch=self.branch,
            shipper=self.shipper,
            owner=self.owner_b,
            origin="طنطا",
            destination="الإسكندرية",
            pickup_date=today - datetime.timedelta(days=3),
            delivery_date=today - datetime.timedelta(days=2),
            client_price=D("900"),
            owner_price=D("700"),
            profit_amount=D("200"),
            status=Waybill.Status.DELIVERED,
            withholding_type=OwnerAgreement.WithholdingType.SAVINGS,
        )
        # تسوية بسطور: احتجاز تأمين على بوليصة أ وادخار على بوليصة ب.
        settlement_a = OwnerSettlement.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.owner_a,
            settlement_date=today - datetime.timedelta(days=1),
            gross_entitlement=D("1000"),
            withholding_total=D("100"),
            net_paid=D("900"),
            status=OwnerSettlement.Status.POSTED,
        )
        OwnerSettlementLine.objects.create(
            settlement=settlement_a,
            waybill=waybill_a,
            entitlement=D("1000"),
            withholding=D("100"),
        )
        # تسوية قديمة بلا سطور: احتجازها كله تأمين (القاعدة القديمة).
        OwnerSettlement.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.owner_b,
            settlement_date=today - datetime.timedelta(days=1),
            gross_entitlement=D("700"),
            withholding_total=D("70"),
            net_paid=D("630"),
            status=OwnerSettlement.Status.POSTED,
        )
        InsuranceRelease.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.owner_a,
            kind=InsuranceRelease.Kind.INSURANCE,
            amount=D("40"),
            release_date=today - datetime.timedelta(days=1),
            treasury_account=self.treasury,
            status=InsuranceRelease.Status.POSTED,
        )
        InsuranceRelease.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.owner_b,
            kind=InsuranceRelease.Kind.SAVINGS,
            amount=D("15"),
            release_date=today - datetime.timedelta(days=1),
            treasury_account=self.treasury,
            status=InsuranceRelease.Status.POSTED,
        )
        # مطالبة تأمين (تُخصم من رصيد التأمين) + مطالبة بلا خصم + مسودة مستثناة.
        OwnerClaim.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.owner_a,
            amount=D("500"),
            amount_applied=D("200"),
            reason="مطالبة تأمين",
            deduction_source=OwnerClaim.Source.INSURANCE,
            claim_date=today - datetime.timedelta(days=2),
            status=OwnerClaim.Status.APPROVED,
        )
        OwnerClaim.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.owner_a,
            amount=D("700"),
            amount_applied=D("100"),
            reason="مطالبة تسوية",
            deduction_source=OwnerClaim.Source.SETTLEMENT,
            claim_date=today - datetime.timedelta(days=2),
            status=OwnerClaim.Status.APPROVED,
        )
        parent_claim = OwnerClaim.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.owner_a,
            amount=D("900"),
            amount_applied=D("0"),
            reason="مطالبة لها باقي",
            deduction_source=OwnerClaim.Source.SETTLEMENT,
            claim_date=today - datetime.timedelta(days=4),
            status=OwnerClaim.Status.APPROVED,
        )
        OwnerClaim.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.owner_a,
            amount=D("600"),
            amount_applied=D("0"),
            reason="باقي المطالبة",
            deduction_source=OwnerClaim.Source.SETTLEMENT,
            claim_date=today - datetime.timedelta(days=1),
            status=OwnerClaim.Status.APPROVED,
            remainder_of=parent_claim,
        )
        OwnerClaim.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.owner_b,
            amount=D("300"),
            amount_applied=D("0"),
            reason="مسودة لا تُحسب",
            deduction_source=OwnerClaim.Source.SETTLEMENT,
            claim_date=today - datetime.timedelta(days=2),
            status=OwnerClaim.Status.DRAFT,
        )
        # عهدة سارية وعهدة معكوسة + دفعة سارية ودفعة مسودة.
        DriverCustody.objects.create(
            company=self.company,
            branch=self.branch,
            driver=driver,
            owner=self.owner_a,
            amount=D("400"),
            amount_recovered=D("150"),
            custody_date=today - datetime.timedelta(days=2),
            treasury_account=self.treasury,
        )
        DriverCustody.objects.create(
            company=self.company,
            branch=self.branch,
            driver=driver,
            owner=self.owner_b,
            amount=D("500"),
            amount_recovered=D("0"),
            custody_date=today - datetime.timedelta(days=2),
            treasury_account=self.treasury,
            status=DriverCustody.Status.REVERSED,
        )
        OwnerAdvance.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.owner_a,
            amount=D("250"),
            amount_recovered=D("100"),
            advance_date=today - datetime.timedelta(days=2),
            treasury_account=self.treasury,
        )
        OwnerAdvance.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.owner_b,
            amount=D("90"),
            advance_date=today - datetime.timedelta(days=2),
            treasury_account=self.treasury,
            status=OwnerAdvance.Status.DRAFT,
        )
        self.today = today

    def _both(self, **kwargs):
        """(مخرج المسار القديم، مخرج المسار المجمّع) لنفس المدخلات."""
        previous = logistics_services._OWNER_BALANCES_LEGACY
        try:
            logistics_services._OWNER_BALANCES_LEGACY = True
            legacy = logistics_reports(self.company, **kwargs)
            logistics_services._OWNER_BALANCES_LEGACY = False
            batched = logistics_reports(self.company, **kwargs)
        finally:
            logistics_services._OWNER_BALANCES_LEGACY = previous
        return legacy, batched

    def _assert_same_balances(self, legacy, batched):
        self.assertEqual(
            [row["id"] for row in legacy["owner_balances"]], [row["id"] for row in batched["owner_balances"]]
        )
        for old, new in zip(legacy["owner_balances"], batched["owner_balances"], strict=True):
            for key in (
                "unsettled_entitlement",
                "insurance_balance",
                "savings_balance",
                "open_claims",
                "claims_remaining",
                "custody_remaining",
                "advances_remaining",
            ):
                self.assertEqual(old[key], new[key], f"{old['name']}: {key}")

    def test_batched_equals_per_owner_with_period_end(self):
        legacy, batched = self._both(
            branch=self.branch, date_from=self.today - datetime.timedelta(days=30), date_to=self.today
        )
        self.assertEqual(len(batched["owner_balances"]), 2)
        self._assert_same_balances(legacy, batched)

    def test_batched_equals_per_owner_without_period_end(self):
        legacy, batched = self._both(branch=self.branch)
        self._assert_same_balances(legacy, batched)

    def test_batched_equals_per_owner_company_wide(self):
        legacy, batched = self._both()
        self._assert_same_balances(legacy, batched)

    def test_query_count_is_flat_in_owners(self):
        """السقف مقيس على نفس الداتا: زيادة الأصحاب لا تزيد الاستعلامات."""
        with CaptureQueriesContext(connection) as small:
            logistics_reports(
                self.company, branch=self.branch, date_from=self.today - datetime.timedelta(days=30), date_to=self.today
            )
        for index in range(6):
            owner = Supplier.objects.create(company=self.company, name=f"صاحب إضافي {index}")
            OwnerClaim.objects.create(
                company=self.company,
                branch=self.branch,
                owner=owner,
                amount=D("100"),
                amount_applied=D("0"),
                reason="مطالبة إضافية",
                deduction_source=OwnerClaim.Source.SETTLEMENT,
                claim_date=self.today - datetime.timedelta(days=1),
                status=OwnerClaim.Status.APPROVED,
            )
            OwnerAdvance.objects.create(
                company=self.company,
                branch=self.branch,
                owner=owner,
                amount=D("80"),
                advance_date=self.today - datetime.timedelta(days=1),
                treasury_account=self.treasury,
            )
        with CaptureQueriesContext(connection) as big:
            report = logistics_reports(
                self.company, branch=self.branch, date_from=self.today - datetime.timedelta(days=30), date_to=self.today
            )
        self.assertEqual(len(report["owner_balances"]), 8)
        growth = len(big.captured_queries) - len(small.captured_queries)
        print(
            f"[perf] owner-balances 2 owners: {len(small.captured_queries)} queries, 8 owners: {len(big.captured_queries)}"
        )
        self.assertLessEqual(growth, 2, f"{len(small.captured_queries)} → {len(big.captured_queries)}")
