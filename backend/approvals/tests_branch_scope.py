"""نطاق الفرع في طلبات الاعتماد المالي.

الطلب نفسه بلا حقل فرع (يخدم سبعة أنواع مستندات)، ففرعه يُقرأ من
مستنده: مستخدم محدود بفرع لا يرى طلبًا على مستند فرع آخر، ولا ينشئ
عليه طلبًا، ولا يعتمده — بينما «كل الفروع» (X-Branch: all) للمدير
يبقى شاملًا، والمستند بلا فرع يبقى مرئيًا في كل الفروع.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import Branch, User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount, TreasuryTransaction
from treasury.services import post_treasury_transaction

MOVEMENT = "TREASURY_MOVEMENT"


class ApprovalBranchScopeTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.other_branch = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        # تواريخ نسبية في الماضي: تاريخ ثابت في المستقبل كان يُرفض عند
        # ترحيل حركة الخزينة (الكود يمنع التواريخ المستقبلية) فتسقط كل
        # اختبارات الملف في setUp — وكانت ستمرّ وحدها بعد ١ يناير ٢٠٢٧
        # بلا أي إصلاح. السنة المالية تُنشأ لسنة التاريخ نفسه.
        self.anchor_date = timezone.localdate() - datetime.timedelta(days=3)
        create_fiscal_year(self.company, self.anchor_date.year)
        self.admin = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.admin, roles["admin"], self.company, self.branch)
        self.accountant = User.objects.create_user(
            username="accountant",
            password="x",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.accountant, roles["accountant"], self.company, self.branch)
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)
        self.client = APIClient()
        self.client.force_authenticate(user=self.accountant)
        gl = get_account(self.company, "1000")
        self.cash = self._treasury("صندوق الفرع الأول", gl, self.branch)
        self.other_cash = self._treasury("صندوق الفرع الثاني", gl, self.other_branch)
        self.movement = self._movement(self.cash)
        self.other_movement = self._movement(self.other_cash)

    def _treasury(self, name, account, branch):
        treasury = TreasuryAccount.objects.create(
            company=self.company,
            name=name,
            kind=TreasuryAccount.Kind.CASH,
            account=account,
            branch=branch,
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=treasury,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("50000"),
            transaction_date=self.anchor_date,
            description=f"تمويل {name}",
            branch=branch,
        )
        return treasury

    def _movement(self, treasury):
        return post_treasury_transaction(
            company=self.company,
            treasury_account=treasury,
            kind=TreasuryTransaction.Kind.PAYMENT,
            amount=Decimal("100"),
            transaction_date=self.anchor_date,
            description="مصروف",
            counterpart_account=get_account(self.company, "6000"),
            branch=treasury.branch,
        )

    def _request(self, movement, **headers):
        return self.admin_client.post(
            "/api/approvals/requests/",
            {"doc_type": MOVEMENT, "document_id": movement.pk, "reason": "مبلغ كبير"},
            format="json",
            **headers,
        )

    def test_list_hides_requests_of_another_branch(self):
        own = self._request(self.movement)
        self.assertEqual(own.status_code, 201, own.content)
        other = self._request(self.other_movement, HTTP_X_BRANCH="all")
        self.assertEqual(other.status_code, 201, other.content)
        resp = self.client.get("/api/approvals/requests/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        ids = {row["id"] for row in resp.data["results"]}
        self.assertEqual(ids, {own.data["id"]})
        # المدير بنطاق كل الفروع يرى الاثنين.
        resp_all = self.admin_client.get("/api/approvals/requests/", HTTP_X_BRANCH="all", format="json")
        self.assertEqual({row["id"] for row in resp_all.data["results"]}, {own.data["id"], other.data["id"]})

    def test_cannot_approve_request_of_another_branch(self):
        other = self._request(self.other_movement, HTTP_X_BRANCH="all")
        self.assertEqual(other.status_code, 201, other.content)
        resp = self.client.post(f"/api/approvals/requests/{other.data['id']}/approve/", format="json")
        self.assertEqual(resp.status_code, 404, resp.content)

    def test_cannot_create_request_on_another_branch_document(self):
        resp = self.client.post(
            "/api/approvals/requests/",
            {"doc_type": MOVEMENT, "document_id": self.other_movement.pk, "reason": "مبلغ كبير"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("فرع آخر", str(resp.data))

    def test_own_branch_request_can_be_created_and_approved(self):
        # الإرسال من منشئ الطلب وحده (M-034) — الإنشاء والاعتماد يفضلوا زي ما هما.
        created = self._request(self.movement)
        self.assertEqual(created.status_code, 201, created.content)
        submitted = self.admin_client.post(f"/api/approvals/requests/{created.data['id']}/submit/", format="json")
        self.assertEqual(submitted.status_code, 200, submitted.content)
        approved = self.client.post(f"/api/approvals/requests/{created.data['id']}/approve/", format="json")
        self.assertEqual(approved.status_code, 200, approved.content)
        self.assertEqual(approved.data["status"], "APPROVED")

    def test_another_user_cannot_submit_someone_elses_draft(self):
        """طلب مسودة ينشئه المدير — محاسب تاني ما يقدرش يبعته للاعتماد."""
        created = self._request(self.movement)
        self.assertEqual(created.status_code, 201, created.content)
        submitted = self.client.post(f"/api/approvals/requests/{created.data['id']}/submit/", format="json")
        self.assertEqual(submitted.status_code, 403, submitted.content)
