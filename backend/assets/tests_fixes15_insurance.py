"""fixes15: فرع خزينة تحصيل التأمين، وعكس التحصيل والاعتماد."""

import datetime
from decimal import Decimal

from accounting.services import get_account, reverse_journal
from core.models import Branch
from treasury.models import TreasuryAccount

from assets.models import AssetInsuranceClaim
from assets.services import (
    approve_insurance_claim,
    collect_insurance_claim,
    create_insurance_claim,
    dispose_asset,
    reverse_insurance_approval,
    reverse_insurance_collection,
)
from assets.tests import AssetsTestBase, gl_balance

D = Decimal


class InsuranceReversalTests(AssetsTestBase):
    def _approved_claim(self):
        self._fund(self.cash, "500000")
        data = self._create_asset(cost="80000", life=60)
        self._acquire_cash(data["id"])
        asset = self._asset(data["id"])
        claim = create_insurance_claim(
            asset,
            incident_date=datetime.date(2027, 2, 1),
            claimed_amount=D("70000"),
            user=self.user,
        )
        return approve_insurance_claim(
            claim, approved_amount=D("60000"), approval_date=datetime.date(2027, 2, 10), user=self.approver
        )

    def _collect(self, claim, amount="25000", account=None):
        return collect_insurance_claim(
            claim,
            amount=D(amount),
            collection_date=datetime.date(2027, 2, 15),
            treasury_account_id=(account or self.cash).id,
            user=self.user,
        )

    def test_collection_treasury_branch_must_match_asset_branch(self):
        claim = self._approved_claim()
        alex = Branch.objects.create(company=self.company, name="الإسكندرية")
        alex_cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=alex,
            name="خزينة الإسكندرية",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        with self.assertRaises(ValueError):
            self._collect(claim, account=alex_cash)
        claim.refresh_from_db()
        alex_cash.refresh_from_db()
        self.assertEqual(claim.collected_amount, D("0"))
        self.assertEqual(claim.collections.count(), 0)
        self.assertEqual(alex_cash.current_balance, D("0"))
        # خزينة فرع الأصل نفسه مقبولة.
        self.cash.branch = self.branch
        self.cash.save(update_fields=["branch"])
        self._collect(claim)
        claim.refresh_from_db()
        self.assertEqual(claim.collected_amount, D("25000"))

    def test_reverse_collection_and_approval_no_double(self):
        claim = self._approved_claim()
        self.cash.refresh_from_db()
        cash_before = self.cash.current_balance
        collection = self._collect(claim)
        self._collect(claim, amount="35000")
        claim.refresh_from_db()
        self.assertEqual(claim.status, AssetInsuranceClaim.Status.COLLECTED)
        # عكس الاعتماد ممنوع وتحصيل قائم.
        with self.assertRaises(ValueError):
            reverse_insurance_approval(claim, user=self.user)
        # عكس تحصيل 25,000: المحصل 35,000 والحالة جزئية والذمة 25,000.
        reverse_insurance_collection(collection, user=self.user)
        claim.refresh_from_db()
        self.assertEqual(claim.collected_amount, D("35000"))
        self.assertEqual(claim.status, AssetInsuranceClaim.Status.PARTIALLY_COLLECTED)
        self.assertEqual(gl_balance(self.company, "1420"), D("25000"))
        with self.assertRaises(ValueError):
            reverse_insurance_collection(collection, user=self.user)
        # عكس الباقي ثم الاعتماد: لا ذمة ولا إيراد والمطالبة مقدمة.
        reverse_insurance_collection(claim.collections.get(amount=D("35000")), user=self.user)
        claim = reverse_insurance_approval(claim, user=self.user)
        self.assertEqual(claim.status, AssetInsuranceClaim.Status.SUBMITTED)
        self.assertEqual(claim.collected_amount, D("0"))
        self.assertEqual(claim.outstanding_amount, D("0"))
        self.assertEqual(gl_balance(self.company, "1420"), D("0"))
        self.assertEqual(gl_balance(self.company, "4220"), D("0"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, cash_before)
        with self.assertRaises(ValueError):
            reverse_insurance_approval(claim, user=self.user)
        # إعادة اعتماد بمبلغ مصحح تعمل.
        claim = approve_insurance_claim(
            claim, approved_amount=D("50000"), approval_date=datetime.date(2027, 2, 20), user=self.approver
        )
        self.assertEqual(gl_balance(self.company, "4220"), D("-50000"))

    def test_gl_reversal_of_collection_journal_syncs_claim(self):
        claim = self._approved_claim()
        collection = self._collect(claim, amount="60000")
        claim.refresh_from_db()
        self.assertEqual(claim.status, AssetInsuranceClaim.Status.COLLECTED)
        # عكس قيد التحصيل من المحاسبة العامة يزامن المطالبة.
        reversal = reverse_journal(collection.journal_entry, created_by=self.user)
        claim.refresh_from_db()
        collection.refresh_from_db()
        self.assertTrue(collection.is_reversed)
        self.assertEqual(claim.collected_amount, D("0"))
        self.assertEqual(claim.status, AssetInsuranceClaim.Status.APPROVED)
        self.assertEqual(gl_balance(self.company, "1420"), D("60000"))
        # عكس العكس يعيد التحصيل.
        reverse_journal(reversal, created_by=self.user)
        claim.refresh_from_db()
        collection.refresh_from_db()
        self.assertFalse(collection.is_reversed)
        self.assertEqual(claim.collected_amount, D("60000"))
        self.assertEqual(claim.status, AssetInsuranceClaim.Status.COLLECTED)

    def test_gl_reversal_of_entitlement_blocked_with_active_collection(self):
        claim = self._approved_claim()
        self._collect(claim)
        with self.assertRaises(ValueError):
            reverse_journal(claim.entitlement_journal, created_by=self.user)
        claim.refresh_from_db()
        self.assertEqual(claim.status, AssetInsuranceClaim.Status.PARTIALLY_COLLECTED)
        self.assertEqual(gl_balance(self.company, "4220"), D("-60000"))


class InsuranceClaimDisposalDateTests(AssetsTestBase):
    def _disposed_asset(self):
        self._fund(self.cash, "500000")
        data = self._create_asset(cost="80000", life=60)
        self._acquire_cash(data["id"])
        asset = self._asset(data["id"])
        dispose_asset(
            asset,
            disposal_date=datetime.date(2027, 3, 1),
            proceeds=D("50000"),
            treasury_account_id=self.cash.id,
            user=self.user,
        )
        asset.refresh_from_db()
        self.assertEqual(asset.status, "DISPOSED")
        self.assertEqual(asset.disposed_at, datetime.date(2027, 3, 1))
        return asset

    def test_incident_after_disposal_refused(self):
        asset = self._disposed_asset()
        with self.assertRaises(ValueError):
            create_insurance_claim(
                asset,
                incident_date=datetime.date(2027, 3, 2),
                claimed_amount=D("10000"),
                user=self.user,
            )
        self.assertEqual(asset.insurance_claims.count(), 0)

    def test_late_claim_for_incident_before_disposal_allowed(self):
        asset = self._disposed_asset()
        claim = create_insurance_claim(
            asset,
            incident_date=datetime.date(2027, 2, 15),
            claimed_amount=D("10000"),
            user=self.user,
        )
        self.assertEqual(claim.status, AssetInsuranceClaim.Status.SUBMITTED)
        self.assertEqual(asset.insurance_claims.count(), 1)
