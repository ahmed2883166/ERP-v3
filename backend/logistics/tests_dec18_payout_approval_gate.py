"""بوابة اعتماد الصرف/الشطب فوق الحد وفصل الأدوار (M-074 — جزء البوابة)."""

from decimal import Decimal

from accounting.models import AccountingSettings
from audit.models import AuditLog
from approvals.models import FinancialApprovalRequest

from .models import OwnerClaim, OwnerClaimSettlement
from .tests import LogisticsBase


class PayoutApprovalGateTests(LogisticsBase):
    def setUp(self):
        super().setUp()
        self.route_price(price="10000")
        self.waybill_data = self.waybill(owner_price="9000")
        resp = self.client.post(
            "/api/logistics/claims/",
            {
                "waybill": self.waybill_data["id"],
                "owner": self.owner.pk,
                "kind": "SHORTAGE",
                "amount": "5000",
                "reason": "عجز حمولة",
                "destination": "SHIPPER",
                "deduction_source": "SETTLEMENT",
                "claim_date": str(self.today),
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.claim_id = resp.data["id"]
        self.client.force_authenticate(user=self.accountant)
        resp = self.client.post(f"/api/logistics/claims/{self.claim_id}/approve/", {}, format="json")
        self.client.force_authenticate(user=self.admin)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.deliver(self.waybill_data["id"])
        self._deduct_from_owner()

    def _deduct_from_owner(self, amount="5000"):
        resp = self.client.post(
            "/api/logistics/owner-settlements/",
            {
                "branch": self.branch.pk,
                "owner": self.owner.pk,
                "waybill_ids": [self.waybill_data["id"]],
                "settlement_date": str(self.today),
                "treasury_account": self.treasury.pk,
                "claims": [{"id": self.claim_id, "amount": amount}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _settle(self, payload):
        return self.accountant_client.post(f"/api/logistics/claims/{self.claim_id}/settle/", payload, format="json")

    def _set_threshold(self, value):
        row = AccountingSettings.objects.get(company=self.company)
        row.logistics_payout_approval_threshold = Decimal(value)
        row.save(update_fields=["logistics_payout_approval_threshold", "updated_at"])

    def _approved_request(self, amount="5000"):
        resp = self.client.post(
            "/api/approvals/requests/",
            {
                "doc_type": "OWNER_CLAIM_SETTLEMENT",
                "document_id": self.claim_id,
                "requested_amount": amount,
                "reason": "اعتماد تسوية المطالبة",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        request_id = resp.data["id"]
        self.assertEqual(self.client.post(f"/api/approvals/requests/{request_id}/submit/").status_code, 200)
        self.client.force_authenticate(user=self.accountant)
        resp = self.client.post(f"/api/approvals/requests/{request_id}/approve/")
        self.client.force_authenticate(user=self.admin)
        self.assertEqual(resp.status_code, 200, resp.content)
        return request_id

    def test_below_threshold_passes_and_decision_is_logged(self):
        # الشطب لازم يكون له سبب مكتوب (حارس «لا شطب صامت» في services.py:1338).
        # التست ده بيفحص بوابة الاعتماد تحت الحد، فبيمرّر السبب عشان يوصلها.
        resp = self._settle(
            {
                "method": "TREASURY",
                "amount": "4000",
                "treasury_account": self.treasury.pk,
                "write_off": True,
                "notes": "فرق غير قابل للتحصيل — شطب معتمد من المراجع",
            }
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        log = AuditLog.objects.filter(action="approval_gate", resource_type="owner_claim").latest("id")
        self.assertEqual(log.details["outcome"], "below_threshold")
        self.assertEqual(Decimal(log.details["threshold"]), Decimal("50000"))

    def test_write_off_above_threshold_without_approval_is_refused(self):
        self._set_threshold("1000")
        resp = self._settle(
            {"method": "TREASURY", "amount": "4000", "treasury_account": self.treasury.pk, "write_off": True}
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        body = str(resp.content, "utf-8")
        self.assertIn("1000", body)
        self.assertIn("اعتماد", body)
        self.assertFalse(OwnerClaimSettlement.objects.filter(claim_id=self.claim_id).exists())
        log = AuditLog.objects.filter(action="approval_gate", resource_type="owner_claim").latest("id")
        self.assertEqual(log.details["outcome"], "refused")

    def test_write_off_above_threshold_with_approved_request_passes(self):
        self._set_threshold("1000")
        request_id = self._approved_request(amount="5000")
        resp = self._settle(
            {
                "method": "TREASURY",
                "amount": "4000",
                "treasury_account": self.treasury.pk,
                "write_off": True,
                "notes": "فرق غير قابل للتحصيل — شطب معتمد",
            }
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        log = AuditLog.objects.filter(action="approval_gate", resource_type="owner_claim").latest("id")
        self.assertEqual(log.details["outcome"], "approved")
        self.assertEqual(log.details["request"], request_id)

    def test_payout_above_threshold_is_gated_too(self):
        self._set_threshold("1000")
        resp = self._settle({"method": "TREASURY", "amount": "5000", "treasury_account": self.treasury.pk})
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertFalse(OwnerClaimSettlement.objects.filter(claim_id=self.claim_id).exists())

    def test_zero_threshold_disables_the_gate_but_keeps_separation_of_duties(self):
        self._set_threshold("0")
        resp = self._settle(
            {
                "method": "TREASURY",
                "amount": "4000",
                "treasury_account": self.treasury.pk,
                "write_off": True,
                "notes": "فرق غير قابل للتحصيل — شطب معتمد",
            }
        )
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_creator_cannot_settle_own_claim_even_below_threshold(self):
        # المطالبة منشأة بحساب admin: تسويتها بنفس المستخدم مرفوضة دائمًا.
        resp = self.client.post(
            f"/api/logistics/claims/{self.claim_id}/settle/",
            {"method": "TREASURY", "amount": "5000", "treasury_account": self.treasury.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("منشئ", str(resp.content, "utf-8"))
        self.assertFalse(OwnerClaimSettlement.objects.filter(claim_id=self.claim_id).exists())

    def test_claim_amount_is_the_resolved_document_total(self):
        from approvals.services import resolve_document

        doc, snapshot, total, _pct, _amount = resolve_document(
            self.company, FinancialApprovalRequest.DocType.OWNER_CLAIM_SETTLEMENT, self.claim_id
        )
        self.assertEqual(doc.pk, self.claim_id)
        self.assertEqual(Decimal(total), Decimal("5000.00"))
        self.assertEqual(snapshot["status"], OwnerClaim.Status.SETTLED)
