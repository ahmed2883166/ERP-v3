"""اختبارات سجل التدقيق: تسجيل تلقائي لدورة الفاتورة والقيد،
تسجيل القيم القديمة والجديدة عند التعديل، فلاتر، وثبات السجل."""

import datetime
from decimal import Decimal
from unittest import mock

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account
from audit.models import AuditLog
from audit.services import log_action
from core.models import Branch, User
from permissions.models import Role, UserRole
from partners.services import create_customer_with_opening
from retail.models import Product, SalesInvoice, Stock
from retail.tests import make_approver, make_company, submit_and_approve_invoice
from treasury.models import TreasuryAccount


class AuditLogTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.approver = make_approver(cls.company, cls.branch)
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل اختبار", opening_balance=0)
        cls.cash = TreasuryAccount.objects.create(
            company=cls.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(cls.company, "1000"),
            current_balance=Decimal("10000"),
        )
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        Stock.objects.create(company=cls.company, branch=cls.branch, product=cls.product, quantity=Decimal("10"))
        cls.today = str(datetime.date.today())

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.approver.refresh_from_db()

    def _create_invoice(self):
        body = {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": self.today,
            "lines": [{"product": self.product.pk, "quantity": "2", "price": "100"}],
        }
        resp = self.client.post("/api/retail/invoices/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data["id"]

    def _entries(self, resource_type, object_id):
        return AuditLog.objects.filter(company=self.company, resource_type=resource_type, object_id=object_id).order_by(
            "created_at"
        )

    def _post_invoice(self, invoice_id):
        submit_and_approve_invoice(self.client, invoice_id, self.approver)
        self.client.force_authenticate(user=self.user)
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_invoice_lifecycle_logged(self):
        inv_id = self._create_invoice()
        self.assertEqual([e.action for e in self._entries("sales_invoice", inv_id)], ["create"])
        self._post_invoice(inv_id)
        resp = self.client.post(
            f"/api/retail/invoices/{inv_id}/reverse/", {"reason": "سبب اختباري للعكس"}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(
            [e.action for e in self._entries("sales_invoice", inv_id)],
            ["create", "submit", "approve", "post", "reverse"],
        )

    def test_journal_entry_logged_on_post(self):
        inv_id = self._create_invoice()
        self._post_invoice(inv_id)
        journal_id = SalesInvoice.objects.get(pk=inv_id).journal_entry_id
        self.assertIsNotNone(journal_id)
        entries = self._entries("journal_entry", journal_id)
        self.assertTrue(any(e.action == "post" for e in entries))

    def test_update_records_old_and_new(self):
        inv_id = self._create_invoice()
        resp = self.client.patch(
            f"/api/retail/invoices/{inv_id}/",
            {"lines": [{"product": self.product.pk, "quantity": "2", "price": "120"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        entry = self._entries("sales_invoice", inv_id).filter(action="update").first()
        self.assertIsNotNone(entry)
        changes = entry.details.get("changes", [])
        price_change = [c for c in changes if c.get("field") == "بند «صنف أ» — السعر"]
        self.assertEqual(len(price_change), 1)
        self.assertEqual(price_change[0]["old"], "100.00")
        self.assertEqual(price_change[0]["new"], "120.00")

    def test_audit_log_is_read_only(self):
        inv_id = self._create_invoice()
        log = self._entries("sales_invoice", inv_id).first()
        for method in ("put", "patch", "delete"):
            resp = getattr(self.client, method)(f"/api/audit/logs/{log.pk}/", {}, format="json")
            self.assertEqual(resp.status_code, 405, (method, resp.content))
        self.assertTrue(AuditLog.objects.filter(pk=log.pk).exists())

    def test_audit_log_filters(self):
        inv_id = self._create_invoice()
        self._post_invoice(inv_id)
        resp = self.client.get("/api/audit/logs/?action=approve", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data["results"]), 1)
        self.assertEqual(resp.data["results"][0]["user_name"], "approver")
        resp = self.client.get(f"/api/audit/logs/?resource_type=sales_invoice&object_id={inv_id}", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data["results"]), 4)
        self.assertEqual([row["action"] for row in resp.data["results"]], ["post", "approve", "submit", "create"])


class AuditFailureAtomicityTests(TestCase):
    """فشل حفظ سجل التدقيق يُفشل العملية ويتراجع بها، لا يبتلعه."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.approver = make_approver(cls.company, cls.branch)
        cls.customer = create_customer_with_opening(company=cls.company, name="عميل اختبار", opening_balance=0)
        cls.product = Product.objects.create(
            company=cls.company,
            name="صنف أ",
            sku="A1",
            purchase_price=Decimal("50"),
            sale_price=Decimal("100"),
            tax_rate=Decimal("0"),
        )
        Stock.objects.create(company=cls.company, branch=cls.branch, product=cls.product, quantity=Decimal("10"))
        cls.today = str(datetime.date.today())

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.approver.refresh_from_db()

    def _invoice_body(self):
        return {
            "branch": self.branch.pk,
            "customer": self.customer.pk,
            "payment_method": "CREDIT",
            "invoice_date": self.today,
            "lines": [{"product": self.product.pk, "quantity": "2", "price": "100"}],
        }

    def test_log_action_propagates_persistence_failure(self):
        with (
            mock.patch.object(AuditLog.objects, "create", side_effect=RuntimeError("audit db down")),
            self.assertRaises(RuntimeError),
        ):
            log_action(
                user=self.user,
                company=self.company,
                action="update",
                resource_type="user",
                object_id=self.user.pk,
            )

    def test_log_action_without_company_is_saved_not_ignored(self):
        entry = log_action(
            user=self.user,
            company=None,
            action="backup",
            resource_type="backup",
            label="system-backup",
        )
        self.assertIsNotNone(entry.pk)
        self.assertIsNone(entry.company_id)
        self.assertEqual(entry.user, self.user)

    def test_log_action_rejects_unsaved_user_instead_of_anonymizing(self):
        with self.assertRaises(ValueError):
            log_action(
                user=User(username="ghost"),
                company=self.company,
                action="update",
                resource_type="user",
            )
        self.assertFalse(AuditLog.objects.filter(company=self.company, resource_type="user").exists())

    def test_invoice_create_rolls_back_when_audit_fails(self):
        with (
            mock.patch.object(AuditLog.objects, "create", side_effect=RuntimeError("audit db down")),
            self.assertRaises(RuntimeError),
        ):
            self.client.post("/api/retail/invoices/", self._invoice_body(), format="json")
        self.assertFalse(SalesInvoice.objects.filter(company=self.company).exists())

    def test_invoice_approve_rolls_back_when_audit_fails(self):
        resp = self.client.post("/api/retail/invoices/", self._invoice_body(), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        invoice_id = resp.data["id"]
        resp = self.client.post(f"/api/retail/invoices/{invoice_id}/submit/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.client.force_authenticate(user=self.approver)
        with (
            mock.patch.object(AuditLog.objects, "create", side_effect=RuntimeError("audit db down")),
            self.assertRaises(RuntimeError),
        ):
            self.client.post(f"/api/retail/invoices/{invoice_id}/approve/", {}, format="json")
        invoice = SalesInvoice.objects.get(pk=invoice_id)
        self.assertEqual(invoice.status, SalesInvoice.Status.PENDING_APPROVAL)
        self.assertIsNone(invoice.approved_by_id)
        self.assertFalse(
            AuditLog.objects.filter(
                company=self.company,
                resource_type="sales_invoice",
                object_id=invoice_id,
                action="approve",
            ).exists()
        )


class AdminChangeAuditTests(TestCase):
    """تغييرات المستخدم/الفرع/الدور/الإسناد تُدقَّق قديمًا وجديدًا."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user = make_company()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع ثانٍ")

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _entry(self, resource_type, object_id, action):
        return AuditLog.objects.filter(
            company=self.company,
            resource_type=resource_type,
            object_id=object_id,
            action=action,
        ).latest("id")

    def test_branch_create_update_delete_audited(self):
        resp = self.client.post("/api/core/branches/", {"name": "فرع جديد"}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        branch_id = resp.data["id"]
        entry = self._entry("branch", branch_id, "create")
        self.assertEqual(entry.user, self.user)
        self.assertEqual(entry.details["snapshot"]["name"], "فرع جديد")

        resp = self.client.patch(f"/api/core/branches/{branch_id}/", {"name": "فرع معدّل"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        entry = self._entry("branch", branch_id, "update")
        self.assertIn({"field": "name", "key": "name", "old": "فرع جديد", "new": "فرع معدّل"}, entry.details["changes"])

        resp = self.client.delete(f"/api/core/branches/{branch_id}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        entry = self._entry("branch", branch_id, "delete")
        self.assertEqual(entry.details["snapshot"]["name"], "فرع معدّل")
        self.assertFalse(Branch.objects.filter(pk=branch_id).exists())

    def test_user_create_update_delete_audited_without_password(self):
        resp = self.client.post(
            "/api/core/users/",
            {
                "username": "clerk",
                "password": "Secret-123-x",
                "role": User.Role.VIEWER,
                "branch": self.branch.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        user_id = resp.data["id"]
        entry = self._entry("user", user_id, "create")
        self.assertEqual(entry.details["snapshot"]["role"], User.Role.VIEWER)
        self.assertNotIn("Secret-123-x", str(entry.details))
        self.assertNotIn("password", entry.details["snapshot"])

        resp = self.client.patch(
            f"/api/core/users/{user_id}/",
            # role للقراءة فقط في بطاقة المستخدم (تغييره عبر إسناد الأدوار —
            # test_role_permissions_and_assignment_audited)، فلا يُرسل هنا.
            {"branch": self.branch2.pk, "is_active": False},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        entry = self._entry("user", user_id, "update")
        self.assertIn(
            {"field": "branch_id", "key": "branch_id", "old": self.branch.pk, "new": self.branch2.pk},
            entry.details["changes"],
        )
        self.assertIn({"field": "is_active", "key": "is_active", "old": True, "new": False}, entry.details["changes"])

        # الحذف من فرع الإدارة: أعد المستخدم لفرع المدير أولًا حتى يظهر له.
        User.objects.filter(pk=user_id).update(branch=self.branch)
        resp = self.client.delete(f"/api/core/users/{user_id}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertEqual(self._entry("user", user_id, "delete").details["snapshot"]["username"], "clerk")

    def test_role_permissions_and_assignment_audited(self):
        resp = self.client.post(
            "/api/permissions/roles/",
            {"code": "auditor", "name_ar": "مدقق", "permission_codes": ["core:view"]},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        role_id = resp.data["id"]
        entry = self._entry("role", role_id, "create")
        self.assertEqual(entry.details["snapshot"]["permissions"], ["core:view"])

        resp = self.client.patch(
            f"/api/permissions/roles/{role_id}/",
            {"permission_codes": ["core:manage", "core:view"]},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        entry = self._entry("role", role_id, "update")
        self.assertIn(
            {"field": "permissions", "key": "permissions", "old": ["core:view"], "new": ["core:manage", "core:view"]},
            entry.details["changes"],
        )

        target = User.objects.create_user(
            username="assigned",
            password="Secret-123-x",
            role=User.Role.VIEWER,
            company=self.company,
            branch=self.branch,
        )
        resp = self.client.post(
            "/api/permissions/user-roles/",
            {"user": target.pk, "role": role_id, "branch": self.branch.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        assignment_id = resp.data["id"]
        entry = self._entry("user_role", assignment_id, "create")
        self.assertEqual(entry.details["snapshot"]["username"], "assigned")
        self.assertEqual(entry.details["snapshot"]["role_code"], "auditor")

        resp = self.client.patch(
            f"/api/permissions/user-roles/{assignment_id}/",
            {"branch": self.branch2.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        entry = self._entry("user_role", assignment_id, "update")
        self.assertIn(
            {"field": "branch_id", "key": "branch_id", "old": self.branch.pk, "new": self.branch2.pk},
            entry.details["changes"],
        )
        self.assertEqual(UserRole.objects.get(pk=assignment_id).branch_id, self.branch2.pk)

    def test_role_permission_change_rolls_back_when_audit_fails(self):
        resp = self.client.post(
            "/api/permissions/roles/",
            {"code": "limited", "name_ar": "محدود", "permission_codes": ["core:view"]},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        role_id = resp.data["id"]
        with (
            mock.patch.object(AuditLog.objects, "create", side_effect=RuntimeError("audit db down")),
            self.assertRaises(RuntimeError),
        ):
            self.client.patch(
                f"/api/permissions/roles/{role_id}/",
                {"permission_codes": ["core:manage"]},
                format="json",
            )
        role = Role.objects.get(pk=role_id)
        self.assertEqual(
            sorted(rp.permission.code for rp in role.role_permissions.select_related("permission__module")),
            ["core:view"],
        )


class AuditSnapshotListOrderTests(TestCase):
    def test_dict_lists_keep_order_and_plain_lists_stay_sorted(self):
        from decimal import Decimal

        from audit.services import audit_snapshot, audit_values

        class Doc:
            lines = [{"n": "ب", "q": Decimal("2")}, {"n": "أ", "q": Decimal("1")}]
            tags = ["z", "a"]

        doc = Doc()
        snap = audit_snapshot(doc, ("lines", "tags"))
        self.assertEqual([row["n"] for row in snap["lines"]], ["ب", "أ"])
        self.assertEqual(snap["tags"], ["a", "z"])
        self.assertEqual(audit_values(doc, ("lines",))["lines"][0]["q"], "2")
