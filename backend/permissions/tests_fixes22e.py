"""fixes22 E: عكس بصلاحية reverse، حارس set-branch، warehouses:post."""

from importlib import import_module

from django.apps import apps
from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import Branch, User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from permissions.models import Permission, Role, RolePermission
from permissions.services import PER_MODULE_ACTIONS, assign_role, seed_default_roles
from purchasing.views import SupplierAdvanceViewSet, SupplierPaymentViewSet
from retail.views import CustomerAdvanceViewSet
from warehouses.views import WarehouseTransferViewSet


class Fixes22eTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "retail")
        self.roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ")

    @staticmethod
    def _permission_pairs(value):
        """زوج واحد أو بدائل `either(...)` — قائمة أزواج (موديول، إجراء)."""
        return (value,) if isinstance(value[0], str) else tuple(value)

    def test_reverse_actions_require_reverse_not_post(self):
        """العكس يُشترط له reverse لا post — ولو صار للمستند بدائل.

        البدائل (`partners`) مسار إضافي، لكن كل بديل لازم يحمل إجراء
        ``reverse`` نفسه: لو دخل بديل بإجراء ``post`` لأصبح من يملك
        الترحيل وحده قادرًا على العكس.
        """
        for viewset, module in (
            (SupplierPaymentViewSet, "purchasing"),
            (SupplierAdvanceViewSet, "purchasing"),
            (CustomerAdvanceViewSet, "retail"),
        ):
            for action in ("reverse", "reverse_recognition"):
                if action not in viewset.permission_map:
                    continue
                pairs = self._permission_pairs(viewset.permission_map[action])
                self.assertIn((module, "reverse"), pairs, (viewset.__name__, action))
                self.assertTrue(all(a == "reverse" for _, a in pairs), (viewset.__name__, action, pairs))
        for action in ("recognize", "allocate", "refund", "post_line"):
            pairs = self._permission_pairs(CustomerAdvanceViewSet.permission_map[action])
            self.assertIn(("retail", "post"), pairs)
            self.assertTrue(all(a == "post" for _, a in pairs), (action, pairs))

    def test_branch_limited_user_cannot_set_branch_to_other(self):
        user = User.objects.create_user(
            username="sales1", password="pass12345", role="sales", company=self.company, branch=self.branch
        )
        assign_role(user, self.roles["sales"], self.company, self.branch)
        client = APIClient()
        client.force_authenticate(user=user)
        resp = client.post("/api/core/users/set-branch/", {"branch": self.branch2.pk}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        user.refresh_from_db()
        self.assertEqual(user.branch_id, self.branch.pk)
        # فرعه نفسه مسموح
        resp = client.post("/api/core/users/set-branch/", {"branch": self.branch.pk}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_admin_can_still_switch_branch(self):
        user = User.objects.create_user(
            username="admin1", password="pass12345", role="admin", company=self.company, branch=self.branch
        )
        assign_role(user, self.roles["admin"], self.company, self.branch)
        client = APIClient()
        client.force_authenticate(user=user)
        resp = client.post("/api/core/users/set-branch/", {"branch": self.branch2.pk}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_warehouses_post_action(self):
        self.assertIn("post", PER_MODULE_ACTIONS["warehouses"])
        self.assertEqual(WarehouseTransferViewSet.permission_map["post"], ("warehouses", "post"))
        # المحاسب (كان يرحّل عبر edit) يملك post افتراضيًا
        self.assertTrue(
            RolePermission.objects.filter(
                role=self.roles["accountant"],
                permission__module__code="warehouses",
                permission__action="post",
            ).exists()
        )

    def test_migration_grants_post_to_existing_edit_roles(self):
        role = Role.objects.create(company=self.company, code="custom_wh", name_ar="مخازن")
        edit = Permission.objects.get(module__code="warehouses", action="edit")
        RolePermission.objects.create(role=role, permission=edit)
        migration = import_module("permissions.migrations.0011_warehouses_post_permission")
        migration.grant_existing_posters(apps, None)
        self.assertTrue(
            RolePermission.objects.filter(
                role=role, permission__module__code="warehouses", permission__action="post"
            ).exists()
        )
        # دور بلا edit لا يأخذ post
        self.assertFalse(
            RolePermission.objects.filter(
                role=self.roles["viewer"],
                permission__module__code="warehouses",
                permission__action="post",
            ).exists()
        )
