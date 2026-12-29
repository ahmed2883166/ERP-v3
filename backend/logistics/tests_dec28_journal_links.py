"""«القيد يبان من الشاشة» — النقل (٢٨ ديسمبر ٢٠٢٦).

أربع عمليات كانت بترحّل قيد وما بتظهر منه حاجة على شاشتها:
- اعتماد مطالبة من رصيد التأمين/الادخار (`owner_claim_insurance`)
- سداد المطالبة للشركة المشحون لها (`owner_claim_settlement`)
- شطب فرق السداد (`owner_claim_settlement_writeoff`)
- خصومات تسوية صاحب العربية (`owner_settlement_deductions`)

الشاشة بتقرأ من رد الـAPI، فالتست بيثبت إن رقم القيد راجع في الرد — لكل
واحد من الأربعة — وإن الغياب بيرجع null مش خطأ.
"""

from decimal import Decimal

from accounting.services import get_account, post_journal

from .models import OwnerClaim, OwnerClaimSettlement, OwnerSettlement
from .services import approve_claim
from .tests import LogisticsBase


class TransportJournalVisibilityTests(LogisticsBase):
    def _claim(self, destination=OwnerClaim.Destination.USER, amount="1000"):
        return OwnerClaim.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.owner,
            amount=Decimal(amount),
            reason="عجز حمولة",
            deduction_source=OwnerClaim.Source.INSURANCE,
            destination=destination,
            claim_date=self.today,
            status=OwnerClaim.Status.DRAFT,
            # مُنشئ غير المُعتمد: حارس منع اعتماد المنشئ لمستنده مفعّل.
            created_by=self.accountant,
        )

    def _claim_rows(self, owner=None):
        url = f"/api/logistics/claims/?company={self.company.pk}"
        if owner:
            url += f"&owner={owner}"
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data["results"] if isinstance(resp.data, dict) else resp.data

    def _posted_entry(self, description, debit="4200", credit="2120", amount="1000"):
        return post_journal(
            company=self.company,
            entry_date=self.today,
            description=description,
            lines=[
                {"account": get_account(self.company, debit), "debit": Decimal(amount)},
                {"account": get_account(self.company, credit), "credit": Decimal(amount)},
            ],
            created_by=self.admin,
            branch=self.branch,
            source_type="owner_claim",
            source_id="0",
        )

    def test_insurance_claim_carries_journal_number(self):
        # اعتماد مطالبة من التأمين يرحّل قيد owner_claim_insurance ويربطه بالمطالبة.
        OwnerSettlement.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.owner,
            settlement_date=self.today,
            withholding_total=Decimal("5000"),
            status=OwnerSettlement.Status.POSTED,
        )
        claim = self._claim()
        approve_claim(claim.pk, company=self.company, actor=self.admin)
        claim.refresh_from_db()
        self.assertIsNotNone(claim.journal_entry_id)
        row = next(r for r in self._claim_rows() if r["id"] == claim.pk)
        self.assertEqual(row["journal_entry"], claim.journal_entry_id)
        self.assertEqual(row["journal_number"], claim.journal_entry.number)

    def test_shipper_settlement_and_write_off_numbers(self):
        # مطالبة موجّهة للمشحون له، ثم سداد بخصم + شطب فرق.
        claim = self._claim(destination=OwnerClaim.Destination.SHIPPER)
        claim.status = OwnerClaim.Status.APPROVED
        claim.journal_entry = self._posted_entry("اعتماد مطالبة للمشحون له")
        claim.save(update_fields=["status", "journal_entry"])
        settlement = OwnerClaimSettlement.objects.create(
            company=self.company,
            branch=self.branch,
            claim=claim,
            owner=self.owner,
            method=OwnerClaimSettlement.Method.TREASURY,
            amount=Decimal("900"),
            write_off=Decimal("100"),
            settlement_date=self.today,
            treasury_account=self.treasury,
        )
        settlement.journal_entry = self._posted_entry("سداد مطالبة المشحون له")
        settlement.write_off_journal_entry = self._posted_entry("شطب فرق سداد المطالبة")
        settlement.save(update_fields=["journal_entry", "write_off_journal_entry"])

        row = next(r for r in self._claim_rows() if r["id"] == claim.pk)
        settlements = row["shipper_settlements"]
        self.assertEqual(len(settlements), 1)
        self.assertEqual(settlements[0]["journal_entry"], settlement.journal_entry_id)
        self.assertEqual(settlements[0]["journal_number"], settlement.journal_entry.number)
        self.assertEqual(settlements[0]["write_off_journal_entry"], settlement.write_off_journal_entry_id)
        self.assertEqual(
            settlements[0]["write_off_journal_number"],
            settlement.write_off_journal_entry.number,
        )

    def test_owner_settlement_carries_deductions_journal_number(self):
        settlement = OwnerSettlement.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.owner,
            settlement_date=self.today,
            status=OwnerSettlement.Status.POSTED,
        )
        settlement.journal_entry = post_journal(
            company=self.company,
            entry_date=self.today,
            description="خصومات تسوية صاحب العربية",
            lines=[
                {"account": get_account(self.company, "2000"), "debit": Decimal("500")},
                {"account": get_account(self.company, "4200"), "credit": Decimal("500")},
            ],
            created_by=self.admin,
            branch=self.branch,
            source_type="owner_settlement_deductions",
            source_id=str(settlement.pk),
        )
        settlement.save(update_fields=["journal_entry"])
        resp = self.client.get(f"/api/logistics/owner-settlements/?company={self.company.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.data["results"] if isinstance(resp.data, dict) else resp.data
        row = next(r for r in rows if r["id"] == settlement.pk)
        self.assertEqual(row["journal_entry"], settlement.journal_entry_id)
        self.assertEqual(row["journal_number"], settlement.journal_entry.number)

    def test_claim_without_journal_returns_null_number(self):
        claim = self._claim()
        row = next(r for r in self._claim_rows() if r["id"] == claim.pk)
        self.assertIsNone(row["journal_entry"])
        self.assertIsNone(row["journal_number"])
        self.assertEqual(row["shipper_settlements"], [])
