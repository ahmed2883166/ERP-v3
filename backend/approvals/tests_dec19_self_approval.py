"""L-018 — منع الاعتماد الذاتي يقرأ إعداد الشركة، والغياب لا يبطّله.

كان حارس الاعتماد في موديول الاعتمادات شرطًا مكتوبًا يدويًا يتجاهل
``prevent_self_approval``، فشركة أوقفت فصل الأدوار تعتمد فواتيرها ولا
تعتمد طلباتها. الآن الحارس واحد في كل الموديولات، والمنع شغال إلا إذا
أوقفته الشركة صراحةً.
"""

from approvals.models import FinancialApprovalRequest
from approvals.services import create_approval_request, submit_approval_request
from approvals.tests import ApprovalTests

DOC = FinancialApprovalRequest.DocType


class SelfApprovalSettingTests(ApprovalTests):
    def _pending_by_admin(self):
        invoice = self._create_sales_invoice()
        req = create_approval_request(
            self.company,
            doc_type=DOC.SALES_INVOICE,
            document_id=invoice["id"],
            user=self.user,
            reason="طلب بلا معتمِد آخر",
        )
        submit_approval_request(req, user=self.user)
        req.refresh_from_db()
        return req

    def test_self_approval_is_blocked_when_the_setting_is_on(self):
        self.company.prevent_self_approval = True
        self.company.save(update_fields=["prevent_self_approval"])
        req = self._pending_by_admin()
        resp = self.client.post(f"/api/approvals/requests/{req.pk}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        req.refresh_from_db()
        self.assertEqual(req.status, FinancialApprovalRequest.Status.PENDING)

    def test_self_approval_is_allowed_when_the_company_turns_it_off(self):
        self.company.prevent_self_approval = False
        self.company.save(update_fields=["prevent_self_approval"])
        req = self._pending_by_admin()
        resp = self.client.post(f"/api/approvals/requests/{req.pk}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        req.refresh_from_db()
        self.assertEqual(req.status, FinancialApprovalRequest.Status.APPROVED)
