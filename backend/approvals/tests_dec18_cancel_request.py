"""إلغاء طلب اعتماد معلّق: منشئه أو معتمِد، بسبب مسجّل.

طلب PENDING لا يُلغى ولا ينتهي كان يحبس مستنده للأبد إن غاب المدير.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from approvals.models import FinancialApprovalRequest
from audit.models import AuditLog
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.models import SalesInvoice

DOC = FinancialApprovalRequest.DocType


class CancelPendingRequestTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.creator = User.objects.create_user(
            username="cancel-creator", password="x", role=User.Role.ACCOUNTANT, company=self.company, branch=self.branch
        )
        assign_role(self.creator, roles["accountant"], self.company, self.branch)
        self.approver = User.objects.create_user(
            username="cancel-approver",
            password="x",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.approver, roles["accountant"], self.company, self.branch)
        self.outsider = User.objects.create_user(
            username="cancel-outsider", password="x", role=User.Role.VIEWER, company=self.company, branch=self.branch
        )
        assign_role(self.outsider, roles["viewer"], self.company, self.branch)
        self.customer = create_customer_with_opening(company=self.company, name="عميل إلغاء", opening_balance=0)
        self.invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="INV-CANCEL-1",
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            subtotal=Decimal("1000"),
            total=Decimal("1000"),
        )
        self.client = APIClient()

    def _request(self):
        return FinancialApprovalRequest.objects.create(
            company=self.company,
            doc_type=DOC.SALES_INVOICE,
            document_id=self.invoice.pk,
            document_number="INV-CANCEL-1",
            requested_amount=Decimal("1000"),
            reason="طلب",
            snapshot={},
            requested_by=self.creator,
            status=FinancialApprovalRequest.Status.PENDING,
        )

    def _cancel(self, user, req, reason="مش محتاج"):
        self.client.force_authenticate(user=user)
        return self.client.post(f"/api/approvals/requests/{req.pk}/cancel/", {"reason": reason}, format="json")

    def test_creator_can_cancel_own_pending_request(self):
        req = self._request()
        resp = self._cancel(self.creator, req)
        self.assertEqual(resp.status_code, 200, resp.content)
        req.refresh_from_db()
        self.assertEqual(req.status, FinancialApprovalRequest.Status.CANCELLED)
        self.assertEqual(req.rejection_reason, "مش محتاج")
        self.assertTrue(
            AuditLog.objects.filter(
                action="cancel", resource_type="financial_approval_request", object_id=req.pk
            ).exists()
        )

    def test_approver_can_cancel_pending_request(self):
        req = self._request()
        resp = self._cancel(self.approver, req, reason="طلب مكرر")
        self.assertEqual(resp.status_code, 200, resp.content)
        req.refresh_from_db()
        self.assertEqual(req.status, FinancialApprovalRequest.Status.CANCELLED)

    def test_outsider_cannot_cancel(self):
        req = self._request()
        resp = self._cancel(self.outsider, req)
        self.assertEqual(resp.status_code, 403, resp.content)
        req.refresh_from_db()
        self.assertEqual(req.status, FinancialApprovalRequest.Status.PENDING)

    def test_cancel_requires_reason(self):
        req = self._request()
        resp = self._cancel(self.creator, req, reason="")
        self.assertEqual(resp.status_code, 400, resp.content)
        req.refresh_from_db()
        self.assertEqual(req.status, FinancialApprovalRequest.Status.PENDING)

    def test_cannot_cancel_non_pending_request(self):
        req = self._request()
        req.status = FinancialApprovalRequest.Status.APPROVED
        req.save(update_fields=["status"])
        resp = self._cancel(self.creator, req)
        self.assertEqual(resp.status_code, 400, resp.content)
