"""تعديل مبلغ طلب اعتماد: مدخلات غير صالحة تردّ 400 لا 500.

``Decimal("nan")`` يمرّ من ``Decimal(str(...))`` ثم يقارَن بـ``>`` فيرفع
InvalidOperation (500)، و``1e999999`` منتهٍ لكن تقريبه يرفع، والمبلغ
السالب/الصفري كان يمرّ. القاعدة صارت واحدة مع الإنشاء:
``parse_requested_amount``.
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


class ApprovalDraftAmountValidationTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        activate_core_modules(self.company)
        activate_activity(self.company, "retail")
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="approval-draft-user", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        self.customer = create_customer_with_opening(company=self.company, name="عميل اعتماد", opening_balance=0)
        self.invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            subtotal=Decimal("1000"),
            total=Decimal("1000"),
        )
        self.request_row = FinancialApprovalRequest.objects.create(
            company=self.company,
            doc_type=FinancialApprovalRequest.DocType.SALES_INVOICE,
            document_id=self.invoice.pk,
            document_number="INV-DRAFT-1",
            requested_amount=Decimal("1000"),
            reason="طلب",
            snapshot={},
            requested_by=self.user,
            status=FinancialApprovalRequest.Status.DRAFT,
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _patch(self, amount):
        return self.client.patch(
            f"/api/approvals/requests/{self.request_row.pk}/", {"requested_amount": amount}, format="json"
        )

    def test_nan_amount_is_rejected_with_400(self):
        resp = self._patch("nan")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_huge_amount_is_rejected_with_400(self):
        resp = self._patch("1e999999")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_negative_amount_is_rejected_with_400(self):
        resp = self._patch("-5")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_amount_above_document_total_is_rejected_with_400(self):
        resp = self._patch("1500")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_valid_amount_is_accepted(self):
        resp = self._patch("500")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.request_row.refresh_from_db()
        self.assertEqual(self.request_row.requested_amount, Decimal("500.00"))
