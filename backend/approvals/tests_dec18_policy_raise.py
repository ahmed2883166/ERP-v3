"""رفع حد الخصم يمر على فصل المهام، والاعتماد الذي يفتح صلاحية ينتهي بعد 30 يومًا.

كان مستخدم واحد يرفع حد الخصم إلى 100%، يخصم ويرحّل، ثم يعيد الحد —
مسجل في التدقيق فقط. الآن الرفع طلب اعتماد يعتمده مستخدم آخر، والاعتماد
الذي يفتح صلاحية ينتهي بعد APPROVAL_VALIDITY_DAYS وتعود السياسة لحدودها
السابقة. اعتماد ترحيل المستند نفسه (sign-off) لا ينتهي.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from approvals.models import DiscountApprovalPolicy, FinancialApprovalRequest
from approvals.services import (
    APPROVAL_VALIDITY_DAYS,
    approve_approval_request,
    expire_stale_approvals,
)
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles


class DiscountPolicyApprovalTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.requester = User.objects.create_user(
            username="policy-requester",
            password="x",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.requester, roles["admin"], self.company)
        self.approver = User.objects.create_user(
            username="policy-approver",
            password="x",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.approver, roles["admin"], self.company)
        self.policy = DiscountApprovalPolicy.objects.create(
            company=self.company, sales_max_discount_pct=Decimal("10"), is_active=True
        )
        self.client = APIClient()

    def _put(self, user, **payload):
        self.client.force_authenticate(user=user)
        return self.client.put("/api/approvals/policy/", payload, format="json")

    def test_raising_limit_creates_approval_request_and_does_not_apply(self):
        resp = self._put(self.requester, sales_max_discount_pct="50")
        self.assertEqual(resp.status_code, 202, resp.content)
        self.policy.refresh_from_db()
        self.assertEqual(self.policy.sales_max_discount_pct, Decimal("10"))
        req = FinancialApprovalRequest.objects.get(
            company=self.company, doc_type=FinancialApprovalRequest.DocType.DISCOUNT_POLICY
        )
        self.assertEqual(req.status, FinancialApprovalRequest.Status.PENDING)
        self.assertEqual(Decimal(req.snapshot["proposed"]["sales_max_discount_pct"]), Decimal("50"))

    def test_another_approver_applies_the_raised_limit(self):
        resp = self._put(self.requester, sales_max_discount_pct="50")
        self.assertEqual(resp.status_code, 202, resp.content)
        req = FinancialApprovalRequest.objects.get(
            company=self.company, doc_type=FinancialApprovalRequest.DocType.DISCOUNT_POLICY
        )
        approve_approval_request(req, user=self.approver)
        self.policy.refresh_from_db()
        self.assertEqual(self.policy.sales_max_discount_pct, Decimal("50"))

    def test_requester_cannot_approve_own_policy_raise(self):
        self._put(self.requester, sales_max_discount_pct="50")
        req = FinancialApprovalRequest.objects.get(
            company=self.company, doc_type=FinancialApprovalRequest.DocType.DISCOUNT_POLICY
        )
        with self.assertRaisesMessage(ValueError, "منشئ"):
            approve_approval_request(req, user=self.requester)

    def test_lowering_limit_applies_directly(self):
        resp = self._put(self.requester, sales_max_discount_pct="5")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.policy.refresh_from_db()
        self.assertEqual(self.policy.sales_max_discount_pct, Decimal("5"))
        self.assertFalse(
            FinancialApprovalRequest.objects.filter(
                company=self.company, doc_type=FinancialApprovalRequest.DocType.DISCOUNT_POLICY
            ).exists()
        )

    def test_approval_expires_after_validity_days_and_policy_reverts(self):
        self._put(self.requester, sales_max_discount_pct="50")
        req = FinancialApprovalRequest.objects.get(
            company=self.company, doc_type=FinancialApprovalRequest.DocType.DISCOUNT_POLICY
        )
        approve_approval_request(req, user=self.approver)
        self.policy.refresh_from_db()
        self.assertEqual(self.policy.sales_max_discount_pct, Decimal("50"))
        # نُقدّم تاريخ الاعتماد 31 يومًا: الطلب ينتهي وتعود السياسة لحدها السابق.
        req.refresh_from_db()
        req.approved_at = timezone.now() - datetime.timedelta(days=APPROVAL_VALIDITY_DAYS + 1)
        req.save(update_fields=["approved_at"])
        expired = expire_stale_approvals(self.company)
        self.assertEqual(expired, 1)
        req.refresh_from_db()
        self.assertEqual(req.status, FinancialApprovalRequest.Status.EXPIRED)
        self.policy.refresh_from_db()
        self.assertEqual(self.policy.sales_max_discount_pct, Decimal("10"))
