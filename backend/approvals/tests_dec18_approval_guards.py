"""حراس الاعتماد: منع الاعتماد الذاتي يتبع إعداد الشركة، والمستند بلا فرع
يحتاج صلاحية كل الفروع.

- منع الاعتماد الذاتي في طلبات الاعتماد كان حارسًا محليًا يتجاهل إعداد
  الشركة (prevent_self_approval): شركة تغلقه (محاسب واحد) يبقى طلبها
  محظورًا للأبد بلا سبب.
- مستند بلا فرع (حركة خزينة على حساب مشترك قديم) كان يعتمده معتمِد أي
  فرع وهو خارج نطاقه.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, seed_default_chart
from approvals.models import FinancialApprovalRequest
from approvals.services import approve_approval_request
from rest_framework.exceptions import PermissionDenied
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules
from partners.services import create_customer_with_opening
from permissions.services import assign_role, seed_default_roles
from retail.models import SalesInvoice
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction

DOC = FinancialApprovalRequest.DocType


class ApprovalGuardsTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.creator = User.objects.create_user(
            username="guard-creator", password="x", role=User.Role.ACCOUNTANT, company=self.company, branch=self.branch
        )
        assign_role(self.creator, roles["accountant"], self.company, self.branch)
        self.other = User.objects.create_user(
            username="guard-other", password="x", role=User.Role.ACCOUNTANT, company=self.company, branch=self.branch
        )
        assign_role(self.other, roles["accountant"], self.company, self.branch)
        self.customer = create_customer_with_opening(
            company=self.company, name="عميل حراس الاعتماد", opening_balance=0
        )
        self.invoice = SalesInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            customer=self.customer,
            number="INV-GUARD-1",
            invoice_date=datetime.date.today(),
            payment_method=SalesInvoice.PaymentMethod.CREDIT,
            subtotal=Decimal("5000"),
            total=Decimal("5000"),
        )
        self.branchless_cash = TreasuryAccount.objects.create(
            company=self.company,
            branch=None,
            name="خزينة مشتركة",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        self.movement = post_treasury_transaction(
            company=self.company,
            treasury_account=self.branchless_cash,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("5000"),
            transaction_date=datetime.date.today(),
            description="حركة بلا فرع",
            created_by=self.creator,
        )

    def _request(self, *, requested_by, doc_type=DOC.TREASURY_MOVEMENT, document_id=None, amount="5000"):
        return FinancialApprovalRequest.objects.create(
            company=self.company,
            doc_type=doc_type,
            document_id=document_id or self.movement.pk,
            document_number="DOC-1",
            requested_amount=Decimal(amount),
            reason="طلب",
            snapshot={},
            requested_by=requested_by,
            status=FinancialApprovalRequest.Status.PENDING,
        )

    def test_self_approval_is_blocked_when_company_prevents_it(self):
        req = self._request(
            requested_by=self.creator, doc_type=DOC.SALES_INVOICE, document_id=self.invoice.pk
        )
        self.assertTrue(self.company.prevent_self_approval)
        with self.assertRaisesMessage(ValueError, "منشئ"):
            approve_approval_request(req, user=self.creator)

    def test_self_approval_is_allowed_when_company_setting_is_off(self):
        self.company.prevent_self_approval = False
        self.company.save(update_fields=["prevent_self_approval"])
        req = self._request(
            requested_by=self.creator, doc_type=DOC.SALES_INVOICE, document_id=self.invoice.pk
        )
        approved = approve_approval_request(req, user=self.creator)
        self.assertEqual(approved.status, FinancialApprovalRequest.Status.APPROVED)

    def test_branchless_document_needs_all_branches_permission(self):
        req = self._request(requested_by=self.creator)
        with self.assertRaisesMessage(PermissionDenied, "كل الفروع"):
            approve_approval_request(req, user=self.other)
