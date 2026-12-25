"""M-034 (الباقي) — المسودة ملك منشئها: الحذف والإرسال من الخدمة لا من العرض.

العرض كان يحرس التعديل والإرسال (`_is_own_draft`)، أما الحذف فكان مفتوحًا:
أي حامل `approvals:edit` يمحو مسودة غيره بلا أن يكون منشئها. والحارس في
الخدمة أيضًا، فأي مسار غير HTTP (أمر إداري، سكربت) يمرّ بنفس القاعدة.
"""

from approvals.models import FinancialApprovalRequest
from approvals.services import (
    create_approval_request,
    delete_approval_request_draft,
    submit_approval_request,
)
from approvals.tests import ApprovalTests
from rest_framework.exceptions import PermissionDenied

DOC = FinancialApprovalRequest.DocType


class DraftOwnerDeleteTests(ApprovalTests):
    def _draft(self):
        invoice = self._create_sales_invoice()
        return create_approval_request(
            self.company,
            doc_type=DOC.SALES_INVOICE,
            document_id=invoice["id"],
            user=self.user,
            reason="خصم على عميل",
        )

    def test_other_user_cannot_delete_the_draft(self):
        req = self._draft()
        self.client.force_authenticate(user=self.approver)
        resp = self.client.delete(f"/api/approvals/requests/{req.pk}/")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertTrue(FinancialApprovalRequest.objects.filter(pk=req.pk).exists())

    def test_creator_deletes_his_own_draft(self):
        req = self._draft()
        resp = self.client.delete(f"/api/approvals/requests/{req.pk}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(FinancialApprovalRequest.objects.filter(pk=req.pk).exists())

    def test_service_refuses_delete_by_another_user(self):
        req = self._draft()
        with self.assertRaises(PermissionDenied):
            delete_approval_request_draft(req, user=self.approver)
        self.assertTrue(FinancialApprovalRequest.objects.filter(pk=req.pk).exists())

    def test_service_refuses_submit_by_another_user(self):
        req = self._draft()
        with self.assertRaises(PermissionDenied):
            submit_approval_request(req, user=self.approver)
        req.refresh_from_db()
        self.assertEqual(req.status, FinancialApprovalRequest.Status.DRAFT)

    def test_creator_submits_his_own_draft(self):
        req = self._draft()
        submitted = submit_approval_request(req, user=self.user)
        self.assertEqual(submitted.status, FinancialApprovalRequest.Status.PENDING)
