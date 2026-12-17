"""fixes29 wave6 — restaurant: سجل تدقيق لطلب الطاولة (إنشاء/تغيير حالة/حذف)
ومنع رجوع الحالة لورا أو مغادرة حالة نهائية."""

from django.test import TestCase
from rest_framework.test import APIClient

from audit.models import AuditLog
from core.models import User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, seed_default_roles
from restaurant.models import RestaurantOrder
from treasury.models import TreasuryAccount
from accounting.services import get_account, seed_default_chart

ORDERS_URL = "/api/restaurant/orders/"


def _setup():
    company = create_company_with_setup(name="شركة المطعم ٣")
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "restaurant")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    admin = User.objects.create_user(
        username="rst_audit_admin",
        password="x",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(admin, roles["admin"], company, branch)
    TreasuryAccount.objects.create(
        company=company,
        name="خزينة المطعم",
        kind=TreasuryAccount.Kind.CASH,
        account=get_account(company, "1000"),
        branch=branch,
    )
    return company, branch, admin


class RestaurantOrderAuditTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = _setup()
        cls.audit = AuditLog.objects.filter(resource_type="restaurant_order")

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def _create(self, table="7", status="PENDING"):
        resp = self.client.post(
            ORDERS_URL,
            {
                "table_number": table,
                "status": status,
                "total_amount": "120.00",
                "branch": self.branch.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.json()["id"]

    def _patch_status(self, order_id, status):
        return self.client.patch(f"{ORDERS_URL}{order_id}/", {"status": status}, format="json")

    def test_create_is_audited(self):
        order_id = self._create()
        rows = self.audit.filter(action="create")
        self.assertEqual(rows.count(), 1)
        row = rows.first()
        self.assertEqual(row.object_id, order_id)
        self.assertEqual(row.company_id, self.company.pk)
        self.assertEqual(row.user_id, self.admin.pk)
        self.assertEqual(row.details["status"], "PENDING")
        self.assertEqual(row.details["total_amount"], "120.00")

    def test_status_change_is_audited(self):
        order_id = self._create()
        resp = self._patch_status(order_id, "PREPARING")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = self.audit.filter(action="update")
        self.assertEqual(rows.count(), 1)
        changes = rows.first().details["changes"]
        self.assertEqual(
            changes,
            [{"field": "status", "key": "status", "old": "PENDING", "new": "PREPARING"}],
        )

    def test_status_cannot_go_backwards(self):
        order_id = self._create()
        self.assertEqual(self._patch_status(order_id, "PAID").status_code, 200)
        resp = self._patch_status(order_id, "PENDING")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("status", resp.json())
        order = RestaurantOrder.objects.get(pk=order_id)
        self.assertEqual(order.status, RestaurantOrder.Status.PAID)
        # الحدث المرفوض لم يُسجَّل: سطر واحد فقط لتغيير الحالة المقبول.
        self.assertEqual(self.audit.filter(action="update").count(), 1)

    def test_paid_and_cancelled_are_terminal(self):
        paid_id = self._create(table="8")
        self.assertEqual(self._patch_status(paid_id, "PAID").status_code, 200)
        self.assertEqual(self._patch_status(paid_id, "CANCELLED").status_code, 400)

        cancelled_id = self._create(table="9")
        self.assertEqual(self._patch_status(cancelled_id, "CANCELLED").status_code, 200)
        self.assertEqual(self._patch_status(cancelled_id, "PREPARING").status_code, 400)

    def test_delete_is_audited(self):
        order_id = self._create(table="11")
        resp = self.client.delete(f"{ORDERS_URL}{order_id}/")
        self.assertEqual(resp.status_code, 204, resp.content)
        rows = self.audit.filter(action="delete")
        self.assertEqual(rows.count(), 1)
        self.assertEqual(rows.first().details["snapshot"]["table_number"], "11")
        self.assertFalse(RestaurantOrder.objects.filter(pk=order_id).exists())

    def test_paid_order_cannot_be_deleted(self):
        order_id = self._create(table="12")
        self.assertEqual(self._patch_status(order_id, "PAID").status_code, 200)
        resp = self.client.delete(f"{ORDERS_URL}{order_id}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertTrue(RestaurantOrder.objects.filter(pk=order_id).exists())

    def test_order_cannot_be_created_in_a_terminal_status(self):
        for terminal in ("PAID", "CANCELLED"):
            resp = self.client.post(
                ORDERS_URL,
                {"table_number": "21", "status": terminal, "total_amount": "50.00", "branch": self.branch.pk},
                format="json",
            )
            self.assertEqual(resp.status_code, 400, resp.content)
            self.assertIn("status", resp.json())
        self.assertFalse(RestaurantOrder.objects.filter(table_number="21").exists())
