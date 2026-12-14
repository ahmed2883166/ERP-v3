"""دفعة ١٤ ديسمبر — المطعم: طلب مدفوع لا يُنقل لفرع آخر بعد ترحيل قبضه."""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import get_account, seed_default_chart
from core.models import Branch, User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role, seed_default_roles, seed_permissions
from restaurant.models import RestaurantOrder
from treasury.models import TreasuryAccount


class PaidOrderBranchTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة المطعم ٢")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "restaurant")
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self.admin = User.objects.create_user(
            username="admin-rest2", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.admin, roles["admin"], self.company, self.branch)
        seed_permissions()
        role = Role.objects.create(company=self.company, code="rest-pay", name_ar="طلبات مدفوعة", description="")
        for permission in Permission.objects.filter(module__code="restaurant"):
            RolePermission.objects.create(role=role, permission=permission)
        self.user = User.objects.create_user(
            username="rest-pay", password="x", role=User.Role.SALES, company=self.company, branch=self.branch
        )
        assign_role(self.user, role, self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)
        TreasuryAccount.objects.create(
            company=self.company,
            branch=self.branch,
            name="صندوق المطعم",
            kind="CASH",
            account=get_account(self.company, "1000"),
            opening_balance=Decimal("10000"),
            current_balance=Decimal("10000"),
        )

    def test_paid_order_cannot_move_branch(self):
        resp = self.client.post(
            "/api/restaurant/orders/",
            {"table_number": "P1", "status": RestaurantOrder.Status.PENDING, "total_amount": "100.00"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        order_id = resp.data["id"]
        resp = self.client.patch(
            f"/api/restaurant/orders/{order_id}/", {"status": RestaurantOrder.Status.PAID}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(RestaurantOrder.objects.get(pk=order_id).status, RestaurantOrder.Status.PAID)

        # صاحب «كل الفروع» يحاول نقل الطلب المدفوع — يُرفض ويبقى على فرعه.
        resp = self.admin_client.patch(
            f"/api/restaurant/orders/{order_id}/", {"branch": self.branch2.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(RestaurantOrder.objects.get(pk=order_id).branch_id, self.branch.pk)
