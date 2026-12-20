"""حالة مطالبة التأمين عند عكس التحصيل: تُستعاد ولا تُشتق من المبلغ.

كان العكس يكتب الحالة من مجموع المال: `collected_amount == 0` ⇒ APPROVED.
فمطالبة مسوَّاة جزئيًا (SETTLED_PARTIAL) أو مرفوضة كانت تعود «معتمدة»
بمجرد أن يصل المحصل للصفر — حالة تخالف تاريخها وتفتح مسارًا لتحصيل جديد
على مطالبة مرفوضة.

القاعدة الآن: الحالة لا تُشتق من مجموع المال. أول تحصيل يلتقط الحالة
الحالية في `status_before_collection`، والعكس يستعيدها بالحرف؛ ولو كانت
اللقطة فارغة (بيانات قديمة) تُترك الحالة كما هي ولا تُخمَّن.
"""

import datetime
from decimal import Decimal

from accounting.services import reverse_journal
from assets.models import AssetInsuranceClaim
from assets.services import (
    approve_insurance_claim,
    collect_insurance_claim,
    create_insurance_claim,
    dispute_insurance_claim,
    reject_insurance_claim,
    reverse_insurance_collection,
    settle_insurance_claim,
)
from assets.tests import AssetsTestBase

D = Decimal


class ClaimStatusRestoreTests(AssetsTestBase):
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

    def _collect(self, claim, amount="25000"):
        return collect_insurance_claim(
            claim,
            amount=D(amount),
            collection_date=datetime.date(2027, 2, 15),
            treasury_account_id=self.cash.id,
            user=self.user,
        )

    def _settled_claim(self):
        """مطالبة مسوَّاة جزئيًا: مقدمة ← مرفوضة ← منازع فيها ← تسوية 40,000."""
        self._fund(self.cash, "500000")
        data = self._create_asset(cost="80000", life=60)
        self._acquire_cash(data["id"])
        asset = self._asset(data["id"])
        submitted = create_insurance_claim(
            asset,
            incident_date=datetime.date(2027, 2, 1),
            claimed_amount=D("70000"),
            user=self.user,
        )
        rejected = reject_insurance_claim(submitted, user=self.approver)
        disputed = dispute_insurance_claim(rejected, user=self.approver)
        return settle_insurance_claim(
            disputed,
            settlement_amount=D("40000"),
            settlement_date=datetime.date(2027, 2, 12),
            user=self.approver,
        )

    def test_reversal_restores_the_exact_prior_status(self):
        settled = self._settled_claim()
        self.assertEqual(settled.status, AssetInsuranceClaim.Status.SETTLED_PARTIAL)

        collection = self._collect(settled, amount="25000")
        settled.refresh_from_db()
        self.assertEqual(settled.status, AssetInsuranceClaim.Status.PARTIALLY_COLLECTED)
        self.assertEqual(settled.status_before_collection, AssetInsuranceClaim.Status.SETTLED_PARTIAL)

        reverse_insurance_collection(collection, user=self.user)
        settled.refresh_from_db()
        self.assertEqual(settled.status, AssetInsuranceClaim.Status.SETTLED_PARTIAL)
        self.assertEqual(settled.status_before_collection, "")
        self.assertEqual(settled.collected_amount, D("0"))

    def test_two_collections_reversed_one_by_one_restore_the_approved_status(self):
        """تحصيلان على مطالبة معتمدة، عكس التاني ثم الأول ⇒ APPROVED والمبلغ صفر."""
        claim = self._approved_claim()
        first = self._collect(claim, amount="25000")
        claim.refresh_from_db()
        self.assertEqual(claim.status_before_collection, AssetInsuranceClaim.Status.APPROVED)
        second = self._collect(claim, amount="35000")
        claim.refresh_from_db()
        self.assertEqual(claim.status, AssetInsuranceClaim.Status.COLLECTED)
        # اللقطة لم تُكتب فوق نفسها عند التحصيل الثاني.
        self.assertEqual(claim.status_before_collection, AssetInsuranceClaim.Status.APPROVED)

        reverse_insurance_collection(second, user=self.user)
        claim.refresh_from_db()
        self.assertEqual(claim.collected_amount, D("25000"))
        self.assertEqual(claim.status, AssetInsuranceClaim.Status.PARTIALLY_COLLECTED)
        self.assertEqual(claim.status_before_collection, AssetInsuranceClaim.Status.APPROVED)

        reverse_insurance_collection(first, user=self.user)
        claim.refresh_from_db()
        self.assertEqual(claim.collected_amount, D("0"))
        self.assertEqual(claim.status, AssetInsuranceClaim.Status.APPROVED)
        self.assertEqual(claim.status_before_collection, "")

    def test_reversing_one_of_two_collections_keeps_the_settlement_status(self):
        """مطالبة مسوَّاة جزئيًا عليها تحصيلان: عكس واحد يترك SETTLED_PARTIAL."""
        settled = self._settled_claim()
        first = self._collect(settled, amount="25000")
        second = self._collect(settled, amount="15000")
        settled.refresh_from_db()
        self.assertEqual(settled.collected_amount, D("40000"))

        reverse_insurance_collection(second, user=self.user)
        settled.refresh_from_db()
        self.assertEqual(settled.collected_amount, D("25000"))
        self.assertEqual(settled.status, AssetInsuranceClaim.Status.SETTLED_PARTIAL)

        reverse_insurance_collection(first, user=self.user)
        settled.refresh_from_db()
        self.assertEqual(settled.collected_amount, D("0"))
        self.assertEqual(settled.status, AssetInsuranceClaim.Status.SETTLED_PARTIAL)

    def test_status_is_not_derived_from_a_zero_amount(self):
        claim = self._approved_claim()
        collection = self._collect(claim, amount="25000")
        # بيانات قديمة: لقطة مفقودة.
        AssetInsuranceClaim.objects.filter(pk=claim.pk).update(status_before_collection="")
        claim.refresh_from_db()
        self.assertEqual(claim.status, AssetInsuranceClaim.Status.PARTIALLY_COLLECTED)

        reverse_journal(collection.journal_entry, created_by=self.user)
        claim.refresh_from_db()
        self.assertEqual(claim.collected_amount, D("0"))
        self.assertEqual(claim.status, AssetInsuranceClaim.Status.PARTIALLY_COLLECTED)
        self.assertNotEqual(claim.status, AssetInsuranceClaim.Status.APPROVED)
