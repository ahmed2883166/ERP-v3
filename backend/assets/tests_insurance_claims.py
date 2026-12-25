"""مطالبات تأمين الأصول: لا إيراد قبل الاعتماد، اعتماد مرة واحدة،
تحصيل جزئي/كامل بلا مضاعفة، وخسارة تلف منفصلة عن التعويض.

المثال: قيمة دفترية 80,000 وتعويض معتمد 60,000.
"""

import datetime
from decimal import Decimal

from django.test import override_settings

from assets.models import AssetInsuranceClaim
from assets.services import (
    approve_insurance_claim,
    collect_insurance_claim,
    create_insurance_claim,
    dispute_insurance_claim,
    reject_insurance_claim,
    settle_insurance_claim,
)
from assets.tests import AssetsTestBase, gl_balance

D = Decimal


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))  # سيناريو 2027 كامل: كل أشهره ماضية
class InsuranceClaimTests(AssetsTestBase):
    def _asset_80k(self):
        self._fund(self.cash, "500000")
        data = self._create_asset(cost="80000", life=60)
        self._acquire_cash(data["id"])
        return self._asset(data["id"])

    def _claim(self, asset, **kw):
        defaults = dict(
            incident_date=datetime.date(2027, 2, 1),
            claimed_amount=D("70000"),
            incident_type="ACCIDENT",
            description="حادث",
            damage_loss_amount=D("10000"),
            user=self.user,
        )
        defaults.update(kw)
        return create_insurance_claim(asset, **defaults)

    def test_no_revenue_before_approval_then_partial_and_full_collection(self):
        asset = self._asset_80k()
        self.assertEqual(asset.net_book_value, D("80000"))
        self.cash.refresh_from_db()
        cash_before = self.cash.current_balance
        claim = self._claim(asset)
        # التسجيل وحده: لا ذمة ولا إيراد ولا مساس بقيمة الأصل.
        self.assertEqual(claim.status, AssetInsuranceClaim.Status.SUBMITTED)
        self.assertEqual(claim.net_book_value_at_incident, D("80000"))
        self.assertEqual(gl_balance(self.company, "1420"), D("0"))
        self.assertEqual(gl_balance(self.company, "4220"), D("0"))
        self.assertEqual(self._asset(asset.id).net_book_value, D("80000"))
        # لا تحصيل قبل الاعتماد، ولا اعتماد فوق المطالب به.
        with self.assertRaises(ValueError):
            collect_insurance_claim(
                claim,
                amount=D("1000"),
                collection_date=datetime.date(2027, 2, 2),
                treasury_account_id=self.cash.id,
                user=self.user,
            )
        with self.assertRaises(ValueError):
            approve_insurance_claim(
                claim, approved_amount=D("70001"), approval_date=datetime.date(2027, 2, 10), user=self.approver
            )
        # اعتماد جزئي 60,000 من مطالبة 70,000 = الاستحقاق.
        claim = approve_insurance_claim(
            claim, approved_amount=D("60000"), approval_date=datetime.date(2027, 2, 10), user=self.approver
        )
        self.assertEqual(gl_balance(self.company, "1420"), D("60000"))
        self.assertEqual(gl_balance(self.company, "4220"), D("-60000"))
        self.assertEqual(self._asset(asset.id).net_book_value, D("80000"))
        # الاعتماد مرة واحدة فقط — لا مضاعفة إيراد.
        with self.assertRaises(ValueError):
            approve_insurance_claim(
                claim, approved_amount=D("60000"), approval_date=datetime.date(2027, 2, 11), user=self.approver
            )
        self.assertEqual(gl_balance(self.company, "4220"), D("-60000"))
        # تحصيل جزئي ثم الباقي؛ الزائد مرفوض.
        with self.assertRaises(ValueError):
            collect_insurance_claim(
                claim,
                amount=D("60001"),
                collection_date=datetime.date(2027, 2, 15),
                treasury_account_id=self.cash.id,
                user=self.user,
            )
        collect_insurance_claim(
            claim,
            amount=D("25000"),
            collection_date=datetime.date(2027, 2, 15),
            treasury_account_id=self.cash.id,
            user=self.user,
        )
        claim.refresh_from_db()
        self.assertEqual(claim.status, AssetInsuranceClaim.Status.PARTIALLY_COLLECTED)
        self.assertEqual(claim.outstanding_amount, D("35000"))
        collect_insurance_claim(
            claim,
            amount=D("35000"),
            collection_date=datetime.date(2027, 3, 1),
            treasury_account_id=self.cash.id,
            user=self.user,
        )
        claim.refresh_from_db()
        self.assertEqual(claim.status, AssetInsuranceClaim.Status.COLLECTED)
        self.assertEqual(claim.collections.count(), 2)
        # الذمة صفر، الإيراد 60,000 مرة واحدة، النقدية +60,000 مرة واحدة.
        self.assertEqual(gl_balance(self.company, "1420"), D("0"))
        self.assertEqual(gl_balance(self.company, "4220"), D("-60000"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, cash_before + D("60000"))
        self.assertEqual(self._asset(asset.id).net_book_value, D("80000"))
        with self.assertRaises(ValueError):
            collect_insurance_claim(
                claim,
                amount=D("1"),
                collection_date=datetime.date(2027, 3, 2),
                treasury_account_id=self.cash.id,
                user=self.user,
            )

    def test_damage_loss_posted_separately_from_compensation(self):
        asset = self._asset_80k()
        claim = self._claim(asset, post_damage_loss=True)
        # خسارة التلف 10,000 خفضت القيمة الدفترية عبر المجمع،
        # والتعويض لم يُثبت بعد.
        self.assertIsNotNone(claim.damage_adjustment_id)
        self.assertEqual(self._asset(asset.id).net_book_value, D("70000"))
        self.assertEqual(gl_balance(self.company, "4220"), D("0"))
        claim = approve_insurance_claim(
            claim, approved_amount=D("60000"), approval_date=datetime.date(2027, 2, 10), user=self.approver
        )
        collect_insurance_claim(
            claim,
            amount=D("60000"),
            collection_date=datetime.date(2027, 2, 20),
            treasury_account_id=self.cash.id,
            user=self.user,
        )
        # التعويض منفصل: لا يعيد القيمة الدفترية ولا يضاعف النقدية.
        self.assertEqual(self._asset(asset.id).net_book_value, D("70000"))
        self.assertEqual(gl_balance(self.company, "4220"), D("-60000"))
        self.assertEqual(gl_balance(self.company, "1420"), D("0"))

    def test_rejected_claim_posts_nothing(self):
        asset = self._asset_80k()
        claim = reject_insurance_claim(self._claim(asset), user=self.user)
        self.assertEqual(claim.status, AssetInsuranceClaim.Status.REJECTED)
        self.assertEqual(gl_balance(self.company, "1420"), D("0"))
        self.assertEqual(gl_balance(self.company, "4220"), D("0"))
        with self.assertRaises(ValueError):
            approve_insurance_claim(
                claim, approved_amount=D("60000"), approval_date=datetime.date(2027, 2, 10), user=self.approver
            )

    def test_api_cycle(self):
        asset = self._asset_80k()
        resp = self.client.post(
            f"/api/assets/insurance-claims/?company={self.company.id}",
            {
                "asset": asset.id,
                "incident_date": "2027-02-01",
                "incident_type": "DAMAGE",
                "claimed_amount": "70000",
                "damage_loss_amount": "10000",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["status"], "SUBMITTED")
        claim_id = resp.data["id"]
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(
            f"/api/assets/insurance-claims/{claim_id}/approve/?company={self.company.id}",
            {"approved_amount": "60000", "approval_date": "2027-02-10"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["outstanding_amount"], "60000.00")
        self.client.force_authenticate(user=self.user)
        resp = self.client.post(
            f"/api/assets/insurance-claims/{claim_id}/collect/?company={self.company.id}",
            {"amount": "60000", "collection_date": "2027-02-20", "treasury_account": self.cash.id},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "COLLECTED")
        self.assertEqual(len(resp.data["collections"]), 1)
        # إعادة التحصيل عبر API مرفوضة 400 لا مضاعفة.
        resp = self.client.post(
            f"/api/assets/insurance-claims/{claim_id}/collect/?company={self.company.id}",
            {"amount": "60000", "collection_date": "2027-02-21", "treasury_account": self.cash.id},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))  # سيناريو 2027 كامل: كل أشهره ماضية
class InsuranceDisputeSettlementTests(AssetsTestBase):
    """مسار المنازعة: مرفوضة ← منازع فيها ← تسوية جزئية/كاملة ← تحصيل.

    التسوية بديل الاعتماد: قيد استحقاق واحد بالمبلغ المتفق عليه،
    والتحصيل بعده كأي تعويض معتمد بلا إيراد ثانٍ.
    """

    def _asset_80k(self):
        self._fund(self.cash, "500000")
        data = self._create_asset(cost="80000", life=60)
        self._acquire_cash(data["id"])
        return self._asset(data["id"])

    def _rejected_claim(self):
        asset = self._asset_80k()
        claim = create_insurance_claim(
            asset,
            incident_date=datetime.date(2027, 2, 1),
            claimed_amount=D("70000"),
            incident_type="ACCIDENT",
            description="حادث",
            damage_loss_amount=D("0"),
            user=self.user,
        )
        reject_insurance_claim(claim, user=self.user)
        return self._claim_row(claim.pk)

    def _approver(self):
        from core.models import User

        return User.objects.create_user(
            username="insurance-approver",
            password="x",
            company=self.company,
            role=User.Role.ADMIN,
        )

    def _claim_row(self, pk):
        return AssetInsuranceClaim.objects.get(pk=pk)

    def test_dispute_then_partial_settlement_posts_once_and_collects(self):
        claim = self._rejected_claim()
        self.assertEqual(claim.status, AssetInsuranceClaim.Status.REJECTED)
        disputed = dispute_insurance_claim(claim, user=self.user)
        self.assertEqual(disputed.status, AssetInsuranceClaim.Status.DISPUTED)
        # المنازعة وحدها لا تُثبت استحقاقًا.
        self.assertEqual(gl_balance(self.company, "1420"), D("0"))
        self.assertEqual(gl_balance(self.company, "4220"), D("0"))

        settled = settle_insurance_claim(
            disputed,
            settlement_amount=D("40000"),
            settlement_date=datetime.date(2027, 3, 1),
            user=self._approver(),
        )
        self.assertEqual(settled.status, AssetInsuranceClaim.Status.SETTLED_PARTIAL)
        self.assertEqual(settled.approved_amount, D("40000"))
        self.assertEqual(gl_balance(self.company, "1420"), D("40000"))
        self.assertEqual(gl_balance(self.company, "4220"), D("-40000"))

        self.cash.refresh_from_db()
        cash_before = self.cash.current_balance
        collect_insurance_claim(
            settled,
            amount=D("40000"),
            collection_date=datetime.date(2027, 3, 5),
            treasury_account_id=self.cash.id,
            user=self.user,
        )
        claim = self._claim_row(claim.pk)
        self.assertEqual(claim.status, AssetInsuranceClaim.Status.COLLECTED)
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, cash_before + D("40000"))
        # لا إيراد ثانٍ عند التحصيل.
        self.assertEqual(gl_balance(self.company, "4220"), D("-40000"))

    def test_full_settlement_marks_settled_full(self):
        claim = self._rejected_claim()
        disputed = dispute_insurance_claim(claim, user=self.user)
        settled = settle_insurance_claim(
            disputed,
            settlement_amount=D("70000"),
            settlement_date=datetime.date(2027, 3, 1),
            user=self._approver(),
        )
        self.assertEqual(settled.status, AssetInsuranceClaim.Status.SETTLED_FULL)
        self.assertEqual(gl_balance(self.company, "1420"), D("70000"))
        self.assertEqual(gl_balance(self.company, "4220"), D("-70000"))

    def test_dispute_only_from_rejected_and_settle_only_from_disputed(self):
        asset = self._asset_80k()
        submitted = create_insurance_claim(
            asset,
            incident_date=datetime.date(2027, 2, 1),
            claimed_amount=D("70000"),
            incident_type="ACCIDENT",
            description="حادث",
            damage_loss_amount=D("0"),
            user=self.user,
        )
        with self.assertRaises(ValueError):
            dispute_insurance_claim(submitted, user=self.user)
        with self.assertRaises(ValueError):
            settle_insurance_claim(
                submitted,
                settlement_amount=D("1000"),
                settlement_date=datetime.date(2027, 3, 1),
                user=self.user,
            )
