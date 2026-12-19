"""M-036 — إلغاء طلب اعتماد مسودة/معلَّق بحالة CANCELLED.

بلا إلغاء كان طلب PENDING يحظر مستنده للأبد إن غاب المدير: لا يُعدَّل
(ليس مسودة) ولا يُرفض (لا قرار فيه) ولا يُحذف (الحذف للمسودة). والاعتماد
المعتمد لا ينتهي بالوقت — يبقى حتى يُنفَّذ مستنده أو يُلغى بقرار مكتوب.
"""

from approvals.models import FinancialApprovalRequest
from approvals.services import create_approval_request, submit_approval_request
from approvals.tests import ApprovalTests

DOC = FinancialApprovalRequest.DocType


class CancelApprovalRequestTests(ApprovalTests):
    def _pending(self):
        invoice = self._create_sales_invoice()
        req = create_approval_request(
            self.company,
            doc_type=DOC.SALES_INVOICE,
            document_id=invoice["id"],
            user=self.user,
            reason="طلب معلَّق",
        )
        submit_approval_request(req, user=self.user)
        req.refresh_from_db()
        return invoice, req

    def test_creator_cancels_his_pending_request_and_the_document_is_free(self):
        invoice, req = self._pending()
        resp = self.client.post(
            f"/api/approvals/requests/{req.pk}/cancel/", {"reason": "مش محتاج اعتماد"}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        req.refresh_from_db()
        self.assertEqual(req.status, FinancialApprovalRequest.Status.CANCELLED)
        # المستند لم يبق محظورًا: طلب جديد على نفس المستند يمرّ.
        resp = self._create_request(DOC.SALES_INVOICE, invoice["id"], reason="طلب جديد")
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_approver_can_cancel_a_stuck_request(self):
        _invoice, req = self._pending()
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/approvals/requests/{req.pk}/cancel/", {"reason": "طلب قديم"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        req.refresh_from_db()
        self.assertEqual(req.status, FinancialApprovalRequest.Status.CANCELLED)

    def test_reason_is_required(self):
        _invoice, req = self._pending()
        resp = self.client.post(f"/api/approvals/requests/{req.pk}/cancel/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        req.refresh_from_db()
        self.assertEqual(req.status, FinancialApprovalRequest.Status.PENDING)

    def test_cancelled_request_cannot_be_approved(self):
        _invoice, req = self._pending()
        self.client.post(f"/api/approvals/requests/{req.pk}/cancel/", {"reason": "سحب"}, format="json")
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/approvals/requests/{req.pk}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_approved_request_is_not_cancellable(self):
        _invoice, req = self._pending()
        self.client.force_authenticate(user=self.approver)
        self.client.post(f"/api/approvals/requests/{req.pk}/approve/", {}, format="json")
        resp = self.client.post(f"/api/approvals/requests/{req.pk}/cancel/", {"reason": "بعد الاعتماد"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
