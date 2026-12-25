"""مطالبة التأمين تُخصم بقدر المتاح لا كل شيء أو لا شيء (M-066).

قبل الإصلاح: رصيد تأمين أقل من المطالبة كان يرفض الاعتماد كله برسالة،
فيبقى الخصم معلّقًا على رصيد لا يزيد إلا بتسويات جديدة.
"""

from decimal import Decimal

from partners.models import Supplier
from treasury.models import TreasuryAccount

from .models import OwnerClaim, OwnerSettlement
from .services import approve_claim, create_owner_settlement, insurance_balance
from .tests import LogisticsBase


class PartialInsuranceClaimTests(LogisticsBase):
    def setUp(self):
        super().setUp()
        self.owner_obj = Supplier.objects.get(pk=self.owner.pk)
        TreasuryAccount.objects.filter(pk=self.treasury.pk).update(current_balance=Decimal("100000"))
        OwnerSettlement.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.owner_obj,
            settlement_date=self.today,
            withholding_total=Decimal("300"),
            status=OwnerSettlement.Status.POSTED,
        )
        self.assertEqual(insurance_balance(self.owner_obj, self.company), Decimal("300.00"))

    def _claim(self, amount, source=OwnerClaim.Source.INSURANCE):
        return OwnerClaim.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.owner_obj,
            amount=Decimal(amount),
            reason="عجز حمولة",
            deduction_source=source,
            destination=OwnerClaim.Destination.USER,
            claim_date=self.today,
            status=OwnerClaim.Status.DRAFT,
            created_by=self.accountant,
        )

    def test_claim_beyond_insurance_balance_is_applied_partially(self):
        claim = self._claim("500")
        approved = approve_claim(claim.pk, company=self.company, actor=self.admin)
        self.assertEqual(approved.amount_applied, Decimal("300.00"))
        self.assertEqual(approved.status, OwnerClaim.Status.PARTIAL)
        self.assertIsNotNone(approved.journal_entry_id)
        # الباقي مطالبة مستقلة مصدرها التسوية، ومبلغها 200.
        remainder = OwnerClaim.objects.filter(
            owner=self.owner_obj, deduction_source=OwnerClaim.Source.SETTLEMENT, status=OwnerClaim.Status.APPROVED
        ).get()
        self.assertEqual(remainder.amount, Decimal("200.00"))
        self.assertIn(f"#{claim.pk}", remainder.reason)
        # الرصيد صفر بعد الخصم الجزئي (لا يبقى مبلغ غير مخصوم في التأمين).
        self.assertEqual(insurance_balance(self.owner_obj, self.company), Decimal("0.00"))

    def test_claim_within_balance_is_settled_in_full_without_a_remainder(self):
        claim = self._claim("200")
        approved = approve_claim(claim.pk, company=self.company, actor=self.admin)
        self.assertEqual(approved.status, OwnerClaim.Status.SETTLED)
        self.assertEqual(approved.amount_applied, Decimal("200.00"))
        self.assertFalse(OwnerClaim.objects.filter(deduction_source=OwnerClaim.Source.SETTLEMENT).exists())

    def test_remainder_can_be_deducted_in_the_owner_settlement(self):
        self.route_price()
        wb = self.waybill()
        for action in ("confirm", "start-transit"):
            self.client.post(f"/api/logistics/waybills/{wb['id']}/{action}/", {}, format="json")
        self.client.post(
            f"/api/logistics/waybills/{wb['id']}/deliver/",
            {"treasury_account": self.treasury.pk},
            format="json",
            HTTP_X_CONFIRM_NEGATIVE_TREASURY="true",
        )
        from .models import Waybill

        delivered = Waybill.objects.get(pk=wb["id"])
        claim = self._claim("500")
        approve_claim(claim.pk, company=self.company, actor=self.admin)
        remainder = OwnerClaim.objects.get(
            owner=self.owner_obj, deduction_source=OwnerClaim.Source.SETTLEMENT, status=OwnerClaim.Status.APPROVED
        )
        settlement = create_owner_settlement(
            company=self.company,
            branch=self.branch,
            owner=self.owner_obj,
            waybill_ids=[delivered.pk],
            treasury_account=self.treasury,
            claim_items=[{"id": remainder.pk, "amount": "200"}],
            actor=self.admin,
        )
        remainder.refresh_from_db()
        self.assertEqual(remainder.amount_applied, Decimal("200.00"))
        self.assertEqual(settlement.claims_total, Decimal("200.00"))


class RemainderClaimLifecycleTests(PartialInsuranceClaimTests):
    """دورة حياة مطالبة الباقي: العكس يسير معها، والصفر قابل للعكس."""

    def test_reversing_the_original_is_refused_while_a_live_remainder_exists(self):
        from .services import reverse_owner_claim

        claim = self._claim("500")
        approve_claim(claim.pk, company=self.company, actor=self.admin)
        with self.assertRaisesMessage(ValueError, "مطالبة باقي"):
            reverse_owner_claim(claim.pk, company=self.company, actor=self.admin)

    def test_reversing_the_remainder_first_then_the_original_works(self):
        from .services import reverse_owner_claim

        claim = self._claim("500")
        approve_claim(claim.pk, company=self.company, actor=self.admin)
        remainder = OwnerClaim.objects.get(remainder_of=claim)
        reverse_owner_claim(remainder.pk, company=self.company, actor=self.admin)
        reversed_original = reverse_owner_claim(claim.pk, company=self.company, actor=self.admin)
        self.assertEqual(reversed_original.status, OwnerClaim.Status.REVERSED)
        self.assertEqual(reversed_original.amount_applied, Decimal("0"))
        self.assertEqual(insurance_balance(self.owner_obj, self.company), Decimal("300.00"))

    def test_original_remaining_is_zero_once_the_remainder_is_moved_out(self):
        claim = self._claim("500")
        approved = approve_claim(claim.pk, company=self.company, actor=self.admin)
        self.assertEqual(approved.remaining, Decimal("0"))

    def test_zero_balance_claim_is_approved_and_reversible(self):
        from .models import InsuranceRelease
        from .services import reverse_owner_claim

        # صرف كل رصيد التأمين: الرصيد صفر، فالمطالبة تُعتمد بلا قيد.
        InsuranceRelease.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.owner_obj,
            amount=Decimal("300"),
            release_date=self.today,
            treasury_account=self.treasury,
            status=InsuranceRelease.Status.POSTED,
        )
        claim = self._claim("200")
        approved = approve_claim(claim.pk, company=self.company, actor=self.admin)
        self.assertEqual(approved.status, OwnerClaim.Status.APPROVED)
        self.assertEqual(approved.amount_applied, Decimal("0"))
        self.assertIsNone(approved.journal_entry_id)
        reversed_claim = reverse_owner_claim(claim.pk, company=self.company, actor=self.admin)
        self.assertEqual(reversed_claim.status, OwnerClaim.Status.REVERSED)
