"""طلب الطاولة بعد الدفع: لا يتغير مبلغه، وكل تعديل له سطر تدقيق.

الطلب المدفوع مستند دُفعت فيه فلوس: إجماليه لا يُعدَّل بعد الدفع، وأي
تغيير مقبول (طاولة، ملاحظات) يُسجَّل في سجل التدقيق — لا تغيير الحالة وحده.
"""

from decimal import Decimal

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


class RestaurantOrderIntegrityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        company = create_company_with_setup(name="شركة المطعم ٤")
        seed_default_chart(company)
        activate_core_modules(company)
        activate_activity(company, "restaurant")
        roles = seed_default_roles(company)
        cls.branch = company.branches.filter(is_main=True).first()
        cls.company = company
        cls.user = User.objects.create_user(
            username="rst_integrity_admin",
            password="x",
            role=User.Role.ADMIN,
            company=company,
            branch=cls.branch,
        )
        assign_role(cls.user, roles["admin"], company, cls.branch)
        TreasuryAccount.objects.create(
            company=company,
            name="خزينة المطعم",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(company, "1000"),
            branch=cls.branch,
        )
        cls.audit = AuditLog.objects.filter(resource_type="restaurant_order")

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _paid_order(self, table="31"):
        resp = self.client.post(
            ORDERS_URL,
            {"table_number": table, "total_amount": "120.00", "branch": self.branch.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        order_id = resp.json()["id"]
        paid = self.client.patch(f"{ORDERS_URL}{order_id}/", {"status": "PAID"}, format="json")
        self.assertEqual(paid.status_code, 200, paid.content)
        return order_id

    def test_paid_order_total_cannot_be_changed(self):
        order_id = self._paid_order()
        resp = self.client.patch(f"{ORDERS_URL}{order_id}/", {"total_amount": "10.00"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("total_amount", resp.json())
        order = RestaurantOrder.objects.get(pk=order_id)
        self.assertEqual(order.total_amount, Decimal("120.00"))

    def test_paid_order_accepts_same_total_without_change(self):
        # الواجهة قد ترسل الكائن كاملًا بقيمته نفسها — لا يُرفض.
        order_id = self._paid_order(table="32")
        resp = self.client.patch(
            f"{ORDERS_URL}{order_id}/",
            {"total_amount": "120.00", "notes": "العميل دفع بالفيزا"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_non_status_edit_is_audited(self):
        order_id = self._paid_order(table="33")
        resp = self.client.patch(f"{ORDERS_URL}{order_id}/", {"table_number": "34"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = self.audit.filter(action="update").order_by("id")
        last = rows.last()
        self.assertEqual(
            last.details["changes"],
            [{"field": "table_number", "key": "table_number", "old": "33", "new": "34"}],
        )

    def test_unchanged_patch_writes_no_audit_row(self):
        order_id = self._paid_order(table="35")
        before = self.audit.filter(action="update").count()
        resp = self.client.patch(f"{ORDERS_URL}{order_id}/", {"notes": ""}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self.audit.filter(action="update").count(), before)
