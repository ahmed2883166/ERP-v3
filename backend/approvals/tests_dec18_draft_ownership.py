"""مسودة طلب الاعتماد ملك منشئها: غيره لا يعدّلها ولا يرسلها ولا يحذفها.

بلا الحارس: معتمِد يعدّل مسودة غيره ثم يعتمدها — الطلب باسم منشئه
والقيم كلها من يد المعتمِد، فيمرّ منع الاعتماد الذاتي بالاسم.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from approvals.models import FinancialApprovalRequest
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.models import SalesInvoice


class DraftOwnershipTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        activate_core_modules(self.company)
        activate_activity(self.company, "retail")
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.creator = User.objects.create_user(
            username="draft-creator", password="x", role=User.Role.SALES, company=self.company, branch=self.branch
        )
        assign_role(self.creator, roles["sales"], self.company, self.branch)
        # صلاحية وحدة الاعتمادات مطلوبة لإنشاء/تعديل الطلب.
        assign_role(self.creator, roles["accountant"], self.company, self.branch)
        self.approver = User.objects.create_user(
            username="draft-approver", password="x", role=User.Role.ACCOUNTANT, company=self.company, branch=self.branch
        )
        assign_role(self.approver, roles["accountant"], self.company, self.branch)
        self.customer = create_customer_with_opening(company=self.company, name="عميل مسودة", opening_balance=0)
        self.invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            subtotal=Decimal("1000"),
            total=Decimal("1000"),
        )
        self.draft = FinancialApprovalRequest.objects.create(
            company=self.company,
            doc_type=FinancialApprovalRequest.DocType.SALES_INVOICE,
            document_id=self.invoice.pk,
            document_number="INV-OWN-1",
            requested_amount=Decimal("1000"),
            reason="طلب",
            snapshot={},
            requested_by=self.creator,
            status=FinancialApprovalRequest.Status.DRAFT,
        )
        self.client = APIClient()

    def _patch(self, user, amount="900"):
        self.client.force_authenticate(user=user)
        return self.client.patch(
            f"/api/approvals/requests/{self.draft.pk}/", {"requested_amount": amount}, format="json"
        )

    def test_other_user_cannot_edit_draft(self):
        resp = self._patch(self.approver)
        self.assertEqual(resp.status_code, 403, resp.content)
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.requested_amount, Decimal("1000"))

    def test_creator_can_edit_draft(self):
        resp = self._patch(self.creator)
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_other_user_cannot_submit_draft(self):
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/approvals/requests/{self.draft.pk}/submit/", {}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.status, FinancialApprovalRequest.Status.DRAFT)

    def test_other_user_cannot_delete_draft(self):
        self.client.force_authenticate(user=self.approver)
        resp = self.client.delete(f"/api/approvals/requests/{self.draft.pk}/")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertTrue(FinancialApprovalRequest.objects.filter(pk=self.draft.pk).exists())

    def test_creator_submits_and_other_approver_approves(self):
        self.client.force_authenticate(user=self.creator)
        resp = self.client.post(f"/api/approvals/requests/{self.draft.pk}/submit/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.client.force_authenticate(user=self.approver)
        resp = self.client.post(f"/api/approvals/requests/{self.draft.pk}/approve/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.status, FinancialApprovalRequest.Status.APPROVED)
