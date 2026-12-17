"""نطاق الفرع في سجل التدقيق — بند 9 (+ بند 65 للصفوف القديمة بلا فرع).

السجل كان مقيّدًا بالشركة وحدها: مستخدم محدود بفرع يقرأ أحداث فروع أخرى.
هنا نُثبّت أن الحدث يُكتب على فرع مستنده (وإلا فرع فاعله)، وأن القائمة
تُصفّى بالفرع النشط، وأن الحدث القديم بلا فرع يبقى ظاهرًا في كل الفروع —
قاعدة المشروع نفسها للصفوف بلا فرع.
"""

import datetime
from decimal import Decimal
from importlib import import_module

from django.test import TestCase
from rest_framework.test import APIClient

from audit.models import AuditLog
from audit.services import log_action
from core.models import Branch, User
from partners.services import create_customer_with_opening
from permissions.models import Role
from permissions.services import assign_role
from retail.models import Product, Stock
from retail.tests import make_approver, make_company

BACKFILL = import_module("audit.migrations.0010_auditlog_branch")


def rows(resp):
    return resp.data["results"] if isinstance(resp.data, dict) and "results" in resp.data else resp.data


class AuditBranchScopeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع ثانٍ")
        cls.accountant_role = Role.objects.get(company=cls.company, code="accountant")
        # محاسب فرع أول: يملك audit:view بلا صلاحية «كل الفروع».
        cls.accountant = cls._user(cls, "acc-audit", cls.branch)

    def setUp(self):
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)
        self.client = APIClient()
        self.client.force_authenticate(user=self.accountant)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.accountant_role.refresh_from_db()
        self.branch2.refresh_from_db()

    def _user(self, username, branch):
        user = User.objects.create_user(
            username=username,
            password="x",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=branch,
        )
        assign_role(user, self.accountant_role, self.company, branch)
        return user

    def _event(self, label, *, branch=None, user=None):
        return log_action(
            user=user,
            company=self.company,
            action="create",
            resource_type="branch",
            label=label,
            branch=branch,
        )

    # ------------------------------------------------ كتابة الفرع على الحدث
    def test_event_takes_document_branch_not_actor_branch(self):
        """المدير (كل الفروع) ينشئ مستند فرع ثانٍ — الحدث على فرع المستند."""
        customer = create_customer_with_opening(company=self.company, name="عميل", opening_balance=0)
        product = Product.objects.create(
            company=self.company,
            name="صنف",
            sku="B1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        Stock.objects.create(company=self.company, branch=self.branch2, product=product, quantity=Decimal("5"))
        resp = self.admin_client.post(
            "/api/retail/invoices/",
            {
                "branch": self.branch2.pk,
                "customer": customer.pk,
                "payment_method": "CREDIT",
                "invoice_date": str(datetime.date.today()),
                "lines": [{"product": product.pk, "quantity": "1", "price": "100"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        # الإرسال والاعتماد والترحيل تمر بخدمات مغلّفة بـ@audited على المستند.
        branch_header = {"HTTP_X_BRANCH": str(self.branch2.pk)}
        approver = make_approver(self.company, self.branch2)
        submitted = self.admin_client.post(
            f"/api/retail/invoices/{invoice_id}/submit/", {}, format="json", **branch_header
        )
        self.assertEqual(submitted.status_code, 200, submitted.content)
        self.admin_client.force_authenticate(user=approver)
        approved = self.admin_client.post(
            f"/api/retail/invoices/{invoice_id}/approve/", {}, format="json", **branch_header
        )
        self.assertEqual(approved.status_code, 200, approved.content)
        self.admin_client.force_authenticate(user=self.admin)
        posted = self.admin_client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json", **branch_header)
        self.assertEqual(posted.status_code, 200, posted.content)
        events = AuditLog.objects.filter(company=self.company, resource_type="sales_invoice", object_id=invoice_id)
        # الأحدث أولًا (ترتيب السجل) — والفرع واحد: فرع المستند.
        self.assertEqual([event.action for event in events], ["post", "approve", "submit", "create"])
        self.assertEqual({event.branch_id for event in events}, {self.branch2.pk})

    def test_event_takes_actor_branch_when_no_document(self):
        event = self._event("حدث محاسب فرع أول", user=self.accountant)
        self.assertEqual(event.branch_id, self.branch.pk)

    def test_event_without_actor_branch_stays_null(self):
        branchless = User.objects.create_user(
            username="admin-nobranch", password="x", role=User.Role.ADMIN, company=self.company, branch=None
        )
        event = self._event("حدث بلا فرع", user=branchless)
        self.assertIsNone(event.branch_id)

    # ------------------------------------------------------ نطاق القائمة
    def test_list_scoped_to_user_branch(self):
        self._event("حدث فرع أول", branch=self.branch)
        self._event("حدث فرع ثانٍ", branch=self.branch2)
        resp = self.client.get("/api/audit/logs/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        labels = {row["label"] for row in rows(resp)}
        self.assertIn("حدث فرع أول", labels)
        self.assertNotIn("حدث فرع ثانٍ", labels)

    def test_list_shows_branch_fields(self):
        self._event("حدث فرع أول", branch=self.branch)
        resp = self.client.get("/api/audit/logs/", format="json")
        row = next(row for row in rows(resp) if row["label"] == "حدث فرع أول")
        self.assertEqual(row["branch"], self.branch.pk)
        self.assertEqual(row["branch_name"], self.branch.name)

    def test_admin_sees_all_branches_and_can_pick_one(self):
        self._event("حدث فرع أول", branch=self.branch)
        self._event("حدث فرع ثانٍ", branch=self.branch2)
        resp = self.admin_client.get("/api/audit/logs/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual({row["label"] for row in rows(resp)}, {"حدث فرع أول", "حدث فرع ثانٍ"})
        resp = self.admin_client.get(f"/api/audit/logs/?branch={self.branch2.pk}", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual({row["label"] for row in rows(resp)}, {"حدث فرع ثانٍ"})

    def test_legacy_event_without_branch_shows_in_every_branch(self):
        """بند 65: الحدث القديم بلا فرع لا يُنسب لفرع ولا يُخفى من فرع."""
        self._event("حدث نظامي بلا فرع")
        for branch in (self.branch, self.branch2):
            client = APIClient()
            client.force_authenticate(user=self._user(f"acc-{branch.pk}", branch))
            resp = client.get("/api/audit/logs/", format="json")
            self.assertEqual(resp.status_code, 200, resp.content)
            self.assertIn("حدث نظامي بلا فرع", {row["label"] for row in rows(resp)})

    def test_branchless_user_denied(self):
        branchless = User.objects.create_user(
            username="acc-nobranch", password="x", role=User.Role.ACCOUNTANT, company=self.company, branch=None
        )
        assign_role(branchless, self.accountant_role, self.company, None)
        client = APIClient()
        client.force_authenticate(user=branchless)
        resp = client.get("/api/audit/logs/", format="json")
        self.assertEqual(resp.status_code, 403, resp.content)


class AuditBranchBackfillPolicyTests(TestCase):
    """قرار ملء الصفوف القديمة: فرع الفاعل حين يكون الانتساب واضحًا فقط."""

    def test_same_company_branch_is_used(self):
        self.assertEqual(BACKFILL.branch_for_existing_row(company_id=1, user_branch_id=7, user_branch_company_id=1), 7)

    def test_actor_without_branch_stays_null(self):
        self.assertIsNone(BACKFILL.branch_for_existing_row(company_id=1, user_branch_id=None, user_branch_company_id=1))

    def test_branch_of_other_company_stays_null(self):
        self.assertIsNone(BACKFILL.branch_for_existing_row(company_id=1, user_branch_id=7, user_branch_company_id=2))

    def test_event_without_company_stays_null(self):
        self.assertIsNone(BACKFILL.branch_for_existing_row(company_id=None, user_branch_id=7, user_branch_company_id=1))
