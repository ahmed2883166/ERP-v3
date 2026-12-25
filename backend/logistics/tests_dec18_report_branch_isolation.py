"""تقرير النقل المقيّد بفرع لا يسرّب مطالبات/عهد/دفعات فرع آخر.

الأقسام owner_balances وdriver_custody_balances كانت تُجمع على مستوى
الشركة حتى مع اختيار فرع، فيرى مستخدم الفرع أرصدة فرع آخر. ومع التصفية
يجب ألا يسقط صاحب عربية له مطالبة/عهدة/دفعة في الفرع بلا بوليصة فيه.
"""

import datetime
from decimal import Decimal

from core.models import Branch
from partners.models import Supplier

from .models import (
    Driver,
    DriverCustody,
    InsuranceRelease,
    OwnerAdvance,
    OwnerClaim,
    OwnerClaimSettlement,
    OwnerSettlement,
)
from .services import logistics_reports
from .tests import LogisticsBase


class ReportBranchIsolationTests(LogisticsBase):
    def setUp(self):
        super().setUp()
        self.branch_b = Branch.objects.create(company=self.company, name="فرع ب", is_main=False)
        today = datetime.date.today()
        driver = Driver.objects.get(pk=self.driver["id"])
        owner = Supplier.objects.get(pk=self.owner.pk)
        OwnerClaim.objects.create(
            company=self.company,
            branch=self.branch,
            owner=owner,
            amount=Decimal("500"),
            reason="عجز فرع أ",
            deduction_source=OwnerClaim.Source.SETTLEMENT,
            claim_date=today,
            status=OwnerClaim.Status.APPROVED,
        )
        OwnerClaim.objects.create(
            company=self.company,
            branch=self.branch_b,
            owner=owner,
            amount=Decimal("700"),
            reason="عجز فرع ب",
            deduction_source=OwnerClaim.Source.SETTLEMENT,
            claim_date=today,
            status=OwnerClaim.Status.APPROVED,
        )
        for br, custody_amount, advance_amount in (
            (self.branch, "300", "200"),
            (self.branch_b, "900", "400"),
        ):
            DriverCustody.objects.create(
                company=self.company,
                branch=br,
                driver=driver,
                owner=owner,
                amount=Decimal(custody_amount),
                custody_date=today,
                treasury_account=self.treasury,
            )
            OwnerAdvance.objects.create(
                company=self.company,
                branch=br,
                owner=owner,
                amount=Decimal(advance_amount),
                advance_date=today,
                treasury_account=self.treasury,
            )
        # صاحب عربية ثانٍ له مطالبة وعهدة ودفعة في فرع أ بلا أي بوليصة فيه.
        OwnerClaim.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.owner2,
            amount=Decimal("150"),
            reason="عجز بلا بوليصة",
            deduction_source=OwnerClaim.Source.SETTLEMENT,
            claim_date=today,
            status=OwnerClaim.Status.APPROVED,
        )
        DriverCustody.objects.create(
            company=self.company,
            branch=self.branch,
            driver=driver,
            owner=self.owner2,
            amount=Decimal("250"),
            custody_date=today,
            treasury_account=self.treasury,
        )
        OwnerAdvance.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.owner2,
            amount=Decimal("50"),
            advance_date=today,
            treasury_account=self.treasury,
        )

        # صاحب عربية له تسوية صرف فقط (بلا بوليصة ولا مطالبة ولا عهدة) في فرع أ،
        # وآخر له صرف تأمين فقط في فرع ب — يظهران بحسب النطاق.
        self.owner_settlement_only = Supplier.objects.create(company=self.company, name="صاحب تسوية فقط")
        OwnerSettlement.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.owner_settlement_only,
            settlement_date=today,
            withholding_total=Decimal("0"),
            status=OwnerSettlement.Status.POSTED,
        )
        self.insurance_only = Supplier.objects.create(company=self.company, name="صاحب صرف تأمين فقط")
        InsuranceRelease.objects.create(
            company=self.company,
            branch=self.branch_b,
            owner=self.insurance_only,
            amount=Decimal("120"),
            release_date=today,
            treasury_account=self.treasury,
            status=InsuranceRelease.Status.POSTED,
        )
        claim_for_settlement = OwnerClaim.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.owner_settlement_only,
            amount=Decimal("75"),
            reason="مطالبة مسوّاة",
            deduction_source=OwnerClaim.Source.SETTLEMENT,
            claim_date=today,
            status=OwnerClaim.Status.APPROVED,
        )
        OwnerClaimSettlement.objects.create(
            company=self.company,
            branch=self.branch,
            claim=claim_for_settlement,
            owner=self.owner_settlement_only,
            method=OwnerClaimSettlement.Method.TREASURY,
            amount=Decimal("75"),
            settlement_date=today,
            treasury_account=self.treasury,
            status=OwnerClaimSettlement.Status.POSTED,
        )

    def _owner_row(self, report, owner):
        return next(r for r in report["owner_balances"] if r["id"] == owner.pk)

    def test_branch_report_shows_only_its_own_claims_custody_and_advances(self):
        rep = logistics_reports(self.company, branch=self.branch)
        row = self._owner_row(rep, self.owner)
        self.assertEqual(Decimal(row["claims_remaining"]), Decimal("500"))
        self.assertEqual(Decimal(row["custody_remaining"]), Decimal("300"))
        self.assertEqual(Decimal(row["advances_remaining"]), Decimal("200"))
        self.assertEqual([r["balance"] for r in rep["driver_custody_balances"]], [str(Decimal("550.00"))])

    def test_owner_with_claim_custody_or_advance_but_no_waybill_still_appears(self):
        rep = logistics_reports(self.company, branch=self.branch)
        row = self._owner_row(rep, self.owner2)
        self.assertEqual(Decimal(row["unsettled_entitlement"]), Decimal("0"))
        self.assertEqual(Decimal(row["claims_remaining"]), Decimal("150"))
        self.assertEqual(Decimal(row["custody_remaining"]), Decimal("250"))
        self.assertEqual(Decimal(row["advances_remaining"]), Decimal("50"))

    def test_branch_report_does_not_label_sections_company_level(self):
        rep = logistics_reports(self.company, branch=self.branch)
        self.assertEqual(rep["company_level_sections"], [])

    def test_company_wide_report_still_totals_every_branch(self):
        rep = logistics_reports(self.company)
        row = self._owner_row(rep, self.owner)
        self.assertEqual(Decimal(row["claims_remaining"]), Decimal("1200"))
        self.assertEqual(Decimal(row["custody_remaining"]), Decimal("1200"))
        self.assertEqual(Decimal(row["advances_remaining"]), Decimal("600"))
        self.assertEqual(rep["company_level_sections"], ["owner_balances", "driver_custody_balances"])
        self.assertEqual(Decimal(self._owner_row(rep, self.owner2)["claims_remaining"]), Decimal("150"))

    def test_api_screen_and_service_share_the_same_branch_scope(self):
        # الشاشة والتصدير يُبنيان من نفس payload الخدمة (views.py) — الاختبار
        # يثبت أن الـAPI لا يضيف فلترًا موازيًا ولا يسقط أرقامًا.
        resp = self.client.get("/api/logistics/reports/", {"branch": self.branch.pk})
        self.assertEqual(resp.status_code, 200, resp.content)
        rep = logistics_reports(self.company, branch=self.branch)
        api_row = next(r for r in resp.data["owner_balances"] if r["id"] == self.owner2.pk)
        self.assertEqual(Decimal(api_row["claims_remaining"]), Decimal("150"))
        self.assertEqual(api_row["claims_remaining"], self._owner_row(rep, self.owner2)["claims_remaining"])
        self.assertEqual(resp.data["company_level_sections"], [])

    def test_owner_with_only_a_settlement_or_insurance_release_is_counted(self):
        rep_branch = logistics_reports(self.company, branch=self.branch)
        ids = {row["id"] for row in rep_branch["owner_balances"]}
        self.assertIn(self.owner_settlement_only.pk, ids)
        self.assertNotIn(self.insurance_only.pk, ids)
        rep_company = logistics_reports(self.company)
        company_ids = {row["id"] for row in rep_company["owner_balances"]}
        self.assertIn(self.owner_settlement_only.pk, company_ids)
        self.assertIn(self.insurance_only.pk, company_ids)
