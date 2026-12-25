"""مسودة ثم ترحيل لصرف التأمين والدفعة المقدمة (M-074 — جزء التدفق)."""

from decimal import Decimal

from accounting.models import AccountingSettings
from audit.models import AuditLog
from treasury.models import TreasuryTransaction

from .models import InsuranceRelease, OwnerAdvance
from .serializers import OwnerAdvanceSerializer
from .tests import LogisticsBase


class PayoutDraftFlowTests(LogisticsBase):
    def _set_threshold(self, value):
        row = AccountingSettings.objects.get(company=self.company)
        row.logistics_payout_approval_threshold = Decimal(value)
        row.save(update_fields=["logistics_payout_approval_threshold", "updated_at"])

    def _advance(self, as_draft=True, amount="1000"):
        payload = {
            "owner": self.owner.pk,
            "amount": amount,
            "advance_date": str(self.today),
            "treasury_account": self.treasury.pk,
        }
        if as_draft:
            payload["as_draft"] = True
        return self.client.post("/api/logistics/owner-advances/", payload, format="json")

    def _post_document(self, kind, pk, client=None):
        client = client or self.accountant_client
        return client.post(f"/api/logistics/{kind}/{pk}/post_document/", {}, format="json")

    def test_advance_draft_moves_no_treasury_and_no_journal(self):
        resp = self._advance()
        self.assertEqual(resp.status_code, 201, resp.content)
        advance = OwnerAdvance.objects.get(pk=resp.data["id"])
        self.assertEqual(advance.status, OwnerAdvance.Status.DRAFT)
        self.assertIsNone(advance.treasury_transaction_id)
        self.treasury.refresh_from_db()
        self.assertEqual(self.treasury.current_balance, Decimal("100000.00"))
        self.assertFalse(TreasuryTransaction.objects.filter(description__contains="دفعة مقدمة").exists())

    def test_posting_the_draft_by_another_user_moves_the_treasury(self):
        advance_id = self._advance().data["id"]
        resp = self._post_document("owner-advances", advance_id)
        self.assertEqual(resp.status_code, 200, resp.content)
        advance = OwnerAdvance.objects.get(pk=advance_id)
        self.assertEqual(advance.status, OwnerAdvance.Status.OPEN)
        self.assertIsNotNone(advance.treasury_transaction_id)
        self.treasury.refresh_from_db()
        self.assertEqual(self.treasury.current_balance, Decimal("99000.00"))

    def test_posting_above_threshold_without_approval_is_refused_and_draft_stays(self):
        self._set_threshold("500")
        advance_id = self._advance().data["id"]
        resp = self._post_document("owner-advances", advance_id)
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("500", str(resp.content, "utf-8"))
        advance = OwnerAdvance.objects.get(pk=advance_id)
        self.assertEqual(advance.status, OwnerAdvance.Status.DRAFT)
        self.assertIsNone(advance.treasury_transaction_id)
        self.treasury.refresh_from_db()
        self.assertEqual(self.treasury.current_balance, Decimal("100000.00"))
        log = AuditLog.objects.filter(action="approval_gate", resource_type="owner_advance").latest("id")
        self.assertEqual(log.details["outcome"], "refused")

    def test_posting_above_threshold_with_approved_request_passes(self):
        self._set_threshold("500")
        advance_id = self._advance().data["id"]
        resp = self.client.post(
            "/api/approvals/requests/",
            {
                "doc_type": "OWNER_ADVANCE",
                "document_id": advance_id,
                "requested_amount": "1000",
                "reason": "اعتماد الدفعة المقدمة",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        request_id = resp.data["id"]
        self.assertEqual(self.client.post(f"/api/approvals/requests/{request_id}/submit/").status_code, 200)
        self.client.force_authenticate(user=self.accountant)
        approved = self.client.post(f"/api/approvals/requests/{request_id}/approve/")
        self.client.force_authenticate(user=self.admin)
        self.assertEqual(approved.status_code, 200, approved.content)
        resp = self._post_document("owner-advances", advance_id)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(OwnerAdvance.objects.get(pk=advance_id).status, OwnerAdvance.Status.OPEN)

    def test_creator_can_post_own_draft_below_the_threshold(self):
        # تحت الحد لا اعتماد، فمن أنشأ المسودة يترحّلها (قاعدة الأب).
        advance_id = self._advance().data["id"]
        resp = self.client.post(f"/api/logistics/owner-advances/{advance_id}/post_document/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(OwnerAdvance.objects.get(pk=advance_id).status, OwnerAdvance.Status.OPEN)
        self.treasury.refresh_from_db()
        self.assertEqual(self.treasury.current_balance, Decimal("99000.00"))

    def test_creator_cannot_post_own_draft_above_the_threshold(self):
        # فوق الحد الفصل قائم على فعل الاعتماد: منشئ الطلب لا يعتمده،
        # فالمسودة لا تُرحَّل بلا اعتماد شخص آخر.
        self._set_threshold("500")
        advance_id = self._advance().data["id"]
        resp = self.client.post(f"/api/logistics/owner-advances/{advance_id}/post_document/", {}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertEqual(OwnerAdvance.objects.get(pk=advance_id).status, OwnerAdvance.Status.DRAFT)
        self.treasury.refresh_from_db()
        self.assertEqual(self.treasury.current_balance, Decimal("100000.00"))

    def test_gate_uses_the_final_amount_not_the_draft_amount(self):
        # مسودة تحت الحد اتعدّل مبلغها لفوق الحد: البوابة تُحسب عند الترحيل
        # على المبلغ النهائي (60000) لا على مبلغ الإنشاء (1000).
        advance_id = self._advance(amount="1000").data["id"]
        OwnerAdvance.objects.filter(pk=advance_id).update(amount=Decimal("60000"))
        resp = self._post_document("owner-advances", advance_id)
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("60000", str(resp.content, "utf-8"))
        self.assertEqual(OwnerAdvance.objects.get(pk=advance_id).status, OwnerAdvance.Status.DRAFT)
        self.treasury.refresh_from_db()
        self.assertEqual(self.treasury.current_balance, Decimal("100000.00"))
        # وتحت الحد بعد التخفيض يمرّ عادي: الفحص على المبلغ الحالي دائمًا.
        OwnerAdvance.objects.filter(pk=advance_id).update(amount=Decimal("1000"))
        ok = self._post_document("owner-advances", advance_id)
        self.assertEqual(ok.status_code, 200, ok.content)

    def test_posted_advance_amount_cannot_be_changed(self):
        advance_id = self._advance(amount="1000").data["id"]
        self._post_document("owner-advances", advance_id)
        advance = OwnerAdvance.objects.get(pk=advance_id)
        serializer = OwnerAdvanceSerializer(advance, data={"amount": "9000"}, partial=True)
        self.assertFalse(serializer.is_valid())
        self.assertIn("amount", serializer.errors)
        # والـAPI أصلًا لا يسمح بتعديل المستند (405) — الحارس طبقة تانية.
        patch = self.client.patch(f"/api/logistics/owner-advances/{advance_id}/", {"amount": "9000"}, format="json")
        self.assertIn(patch.status_code, (403, 405), patch.content)
        advance.refresh_from_db()
        self.assertEqual(advance.amount, Decimal("1000.00"))

    def test_draft_advance_amount_is_still_editable(self):
        advance_id = self._advance(amount="1000").data["id"]
        draft = OwnerAdvance.objects.get(pk=advance_id)
        serializer = OwnerAdvanceSerializer(draft, data={"amount": "1200"}, partial=True)
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_insurance_release_draft_and_post(self):
        from .services import create_insurance_release_draft

        # الرصيد نفسه ليس موضوع الاختبار، لكنه حقيقي لا مُموَّه: الترحيل
        # يعيد فحص الكفاية داخل معاملته (حارس التزامن)، فالتمويه كان سيمرّر
        # اختبارًا لا يشبه الواقع. تسوية مرحّلة باحتجاز 3000 تعطي الرصيد.
        from .models import OwnerSettlement

        OwnerSettlement.objects.create(
            company=self.company,
            branch=self.branch,
            owner=self.owner,
            settlement_date=self.today,
            withholding_total=Decimal("3000"),
            status=OwnerSettlement.Status.POSTED,
        )
        release = create_insurance_release_draft(
            company=self.company,
            branch=self.branch,
            owner=self.owner,
            amount=Decimal("1000"),
            release_date=self.today,
            treasury_account=self.treasury,
            actor=self.admin,
        )
        self.assertEqual(release.status, InsuranceRelease.Status.DRAFT)
        self.assertIsNone(release.treasury_transaction_id)
        self.treasury.refresh_from_db()
        before = self.treasury.current_balance
        self._set_threshold("500")
        refused = self._post_document("insurance-releases", release.pk)
        self.assertEqual(refused.status_code, 403, refused.content)
        self.assertEqual(InsuranceRelease.objects.get(pk=release.pk).status, InsuranceRelease.Status.DRAFT)
        self.treasury.refresh_from_db()
        self.assertEqual(self.treasury.current_balance, before)
        self._set_threshold("0")
        posted = self._post_document("insurance-releases", release.pk)
        self.assertEqual(posted.status_code, 200, posted.content)
        self.assertEqual(InsuranceRelease.objects.get(pk=release.pk).status, InsuranceRelease.Status.POSTED)
