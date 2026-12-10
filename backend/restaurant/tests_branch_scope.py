"""نطاق الفرع في طلبات المطعم — بند 44.

الطلب كان مقيّدًا بالشركة وحدها بلا حقل فرع: مستخدم فرع يقرأ طلبات فروع
أخرى ولا فرع يُكتب عند الإنشاء. هنا نُثبّت أن الإنشاء يملأ فرع المستخدم،
وأن القائمة تُصفّى بالفرع، وأن الطلب القديم بلا فرع يبقى ظاهرًا في كل
الفروع (بند 65) — قاعدة المشروع للصفوف بلا فرع.
"""

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import Branch, User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role, seed_default_roles, seed_permissions
from restaurant.models import RestaurantOrder


def rows(resp):
    return resp.data["results"] if isinstance(resp.data, dict) and "results" in resp.data else resp.data


class RestaurantOrderBranchTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة المطعم")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "restaurant")
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self.admin = User.objects.create_user(
            username="admin-rest", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.admin, roles["admin"], self.company, self.branch)
        # مستخدم محدود بفرع أول: صلاحيات موديول المطعم وحدها (بلا كل الفروع).
        seed_permissions()
        role = Role.objects.create(company=self.company, code="rest-order", name_ar="طلبات مطعم", description="")
        for permission in Permission.objects.filter(module__code="restaurant"):
            RolePermission.objects.create(role=role, permission=permission)
        self.user = User.objects.create_user(
            username="rest-branch", password="x", role=User.Role.SALES, company=self.company, branch=self.branch
        )
        assign_role(self.user, role, self.company, self.branch)
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _create(self, client, table, **extra):
        body = {"table_number": table, "status": RestaurantOrder.Status.PENDING, "total_amount": "100.00"}
        body.update(extra)
        return client.post("/api/restaurant/orders/", body, format="json")

    def test_create_fills_user_branch(self):
        resp = self._create(self.client, "1")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["branch"], self.branch.pk)
        self.assertEqual(resp.data["branch_name"], self.branch.name)
        self.assertEqual(RestaurantOrder.objects.get(pk=resp.data["id"]).branch_id, self.branch.pk)

    def test_create_in_other_branch_refused(self):
        resp = self._create(self.client, "2", branch=self.branch2.pk)
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertFalse(RestaurantOrder.objects.filter(table_number="2").exists())

    def test_list_scoped_to_user_branch(self):
        self._create(self.admin_client, "A1", branch=self.branch.pk)
        self._create(self.admin_client, "A2", branch=self.branch2.pk)
        resp = self.client.get("/api/restaurant/orders/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual({row["table_number"] for row in rows(resp)}, {"A1"})
        # صاحب «كل الفروع» يرى الكل بترويسة all، ويضيّق باختيار فرع صريح.
        resp = self.admin_client.get("/api/restaurant/orders/", HTTP_X_BRANCH="all", format="json")
        self.assertEqual({row["table_number"] for row in rows(resp)}, {"A1", "A2"})
        resp = self.admin_client.get(f"/api/restaurant/orders/?branch={self.branch2.pk}", format="json")
        self.assertEqual({row["table_number"] for row in rows(resp)}, {"A2"})

    def test_legacy_order_without_branch_shows_in_every_branch(self):
        """بند 65: طلب أُنشئ قبل العمود لا يُنسب لفرع ولا يُخفى من فرع."""
        RestaurantOrder.objects.create(company=self.company, table_number="L1", total_amount=Decimal("50"))
        resp = self.client.get("/api/restaurant/orders/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIn("L1", {row["table_number"] for row in rows(resp)})
        resp = self.admin_client.get(f"/api/restaurant/orders/?branch={self.branch2.pk}", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIn("L1", {row["table_number"] for row in rows(resp)})

    def test_branch_user_can_update_local_order_without_changing_branch(self):
        resp = self._create(self.client, "U1")
        self.assertEqual(resp.status_code, 201, resp.content)
        order = RestaurantOrder.objects.get(pk=resp.data["id"])
        path = f"/api/restaurant/orders/{order.pk}/"
        resp = self.client.patch(path, {"notes": "updated"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["branch"], self.branch.pk)
        self.assertEqual(resp.data["notes"], "updated")

    def test_branch_user_cannot_assign_order_outside_own_branch(self):
        resp = self._create(self.client, "U2")
        self.assertEqual(resp.status_code, 201, resp.content)
        order = RestaurantOrder.objects.get(pk=resp.data["id"])
        path = f"/api/restaurant/orders/{order.pk}/"
        for method in (self.client.patch, self.client.put):
            for branch in (self.branch2.pk, None):
                with self.subTest(method=method.__name__, branch=branch):
                    body = {
                        "branch": branch,
                        "notes": "unauthorized transfer",
                        "table_number": order.table_number,
                        "total_amount": "100.00",
                    }
                    resp = method(path, body, format="json")
                    self.assertEqual(resp.status_code, 403, resp.content)
                    order.refresh_from_db()
                    self.assertEqual(order.branch_id, self.branch.pk)
                    self.assertEqual(order.notes, "")

    def test_company_admin_can_move_order_to_another_branch(self):
        resp = self._create(self.client, "U3")
        self.assertEqual(resp.status_code, 201, resp.content)
        order = RestaurantOrder.objects.get(pk=resp.data["id"])
        path = f"/api/restaurant/orders/{order.pk}/"
        resp = self.admin_client.patch(path, {"branch": self.branch2.pk}, format="json", HTTP_X_BRANCH="all")
        self.assertEqual(resp.status_code, 200, resp.content)
        order.refresh_from_db()
        self.assertEqual(order.branch_id, self.branch2.pk)
        self.assertEqual(self.client.get(path).status_code, 404)

    def test_updating_legacy_order_without_reassignment_preserves_legacy_visibility(self):
        order = RestaurantOrder.objects.create(company=self.company, table_number="L2", total_amount=Decimal("50"))
        path = f"/api/restaurant/orders/{order.pk}/"
        resp = self.client.patch(path, {"branch": None, "notes": "historical order"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        order.refresh_from_db()
        self.assertIsNone(order.branch_id)
        self.assertEqual(self.admin_client.get(path, HTTP_X_BRANCH=str(self.branch2.pk)).status_code, 200)

    def test_branchless_user_denied(self):
        branchless = User.objects.create_user(
            username="rest-nobranch", password="x", role=User.Role.SALES, company=self.company, branch=None
        )
        client = APIClient()
        client.force_authenticate(user=branchless)
        resp = client.get("/api/restaurant/orders/", format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
