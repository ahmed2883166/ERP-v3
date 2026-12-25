"""بذر تلقائي لصلاحيات دور admin بعد كل migrate.

العيب الكامن: دور admin يأخذ كل الصلاحيات لحظة إنشاء الشركة. أي موديول أو
إجراء جديد يُضاف بعد ذلك لا يصل إلى الشركات القائمة، فيرد المالك 403 على
شاشات الموديول الجديد ويبدو البرنامج كأنه باظ.

المطلوب هنا:
- الموديول/الإجراء الجديد يوصل لدور admin تلقائيًا، والمستخدم العادي لا يأخذه.
- التكرار بلا أثر (idempotent).
- صلاحية أزالها المالك صراحة لا يعيدها البذر.
- الأدوار الأخرى لا تُمسّ.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from core.tests_branch_scoping import make_company
from modules.models import Module
from permissions.apps import _grant_admin_permissions
from permissions.models import (
    Permission,
    Role,
    RolePermission,
    RolePermissionRemoval,
    UserRole,
)
from permissions.services import (
    assign_role,
    get_user_permissions,
    grant_missing_admin_permissions,
    role_permission_codes,
)


class AdminPermissionBackfillTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.owner = make_company()
        self.admin_role = Role.objects.get(company=self.company, code="admin")
        self.sales_role = Role.objects.get(company=self.company, code="sales")
        self.sales_user = User.objects.create_user(
            username="sales-user",
            password="<redacted>",
            role=User.Role.SALES,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.sales_user, self.sales_role, self.company, self.branch)
        # من يملك سحب صلاحية من دور «admin» هو المشرف العام وحده: حارس
        # «لا تسحب صلاحية من دورك أنت» يمنع مدير الشركة من سحبها من نفسه.
        self.root = User.objects.create_superuser(
            username="root",
            password="<redacted>",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )

    def _new_module_permission(self):
        """موديول جديد بإجراء جديد — يحاكي موديولًا يُضاف بعد إنشاء الشركة."""
        module = Module.objects.create(
            code="lab",
            name_ar="معمل تحاليل",
            name_en="Lab",
            version="1.0.0",
            is_available=True,
        )
        permission = Permission.objects.create(module=module, action="view")
        return module, permission

    def test_new_module_permission_reaches_admin_after_migrate(self):
        module, permission = self._new_module_permission()
        self.assertFalse(RolePermission.objects.filter(role=self.admin_role, permission=permission).exists())

        granted = grant_missing_admin_permissions()

        self.assertGreaterEqual(granted, 1)
        self.assertTrue(RolePermission.objects.filter(role=self.admin_role, permission=permission).exists())
        self.assertIn("lab:view", get_user_permissions(self.owner, self.company))
        # الأدوار الأخرى لا تُمسّ
        self.assertFalse(RolePermission.objects.filter(role=self.sales_role, permission=permission).exists())
        self.assertNotIn("lab:view", get_user_permissions(self.sales_user, self.company))

    def test_backfill_is_idempotent(self):
        self._new_module_permission()
        grant_missing_admin_permissions()
        before = RolePermission.objects.filter(role=self.admin_role).count()
        self.assertEqual(grant_missing_admin_permissions(), 0)
        self.assertEqual(RolePermission.objects.filter(role=self.admin_role).count(), before)

    def test_explicitly_removed_permission_is_not_restored(self):
        module, permission = self._new_module_permission()
        grant_missing_admin_permissions()
        self.assertIn("lab:view", role_permission_codes(self.admin_role))

        # إسنادات الدور تُنقل إلى مستوى الشركة أولًا: دور مسند على فرع لا
        # يُكتب عليه `core:branch_all` (الحارس في serializers)، وكتابة قائمة
        # صلاحيات الدور تمرّ بالحارس كاملة. نقل الإسناد لا يغيّر ما يقيسه
        # التست: الصلاحية أُزيلت بيد المالك، والبذر لا يعيدها.
        UserRole.objects.filter(role=self.admin_role).update(branch=None)

        client = APIClient()
        client.force_authenticate(user=self.root)
        codes = [code for code in role_permission_codes(self.admin_role) if code != "lab:view"]
        response = client.patch(
            f"/api/permissions/roles/{self.admin_role.pk}/",
            {"permission_codes": codes},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertFalse(RolePermission.objects.filter(role=self.admin_role, permission=permission).exists())
        self.assertTrue(RolePermissionRemoval.objects.filter(role=self.admin_role, permission=permission).exists())

        # migrate جديد لا يعيد الصلاحية التي أزالها المالك بيده
        grant_missing_admin_permissions()
        self.assertFalse(RolePermission.objects.filter(role=self.admin_role, permission=permission).exists())

    def test_branch_scoped_role_cannot_be_given_branch_all(self):
        """إضافة `core:branch_all` لدور مسند على فرع تُرفض.

        الحارس على **الإضافة** لا على الوجود: الدور القياسي (admin) مسند
        لفرع ويحمل الصلاحية أصلًا، فمنع «وجودها» كان يرفض أي تعديل صلاحيات
        عليه (400) بلا أن يمنع الحالة الموهمة. الحالة تُخلق بالإضافة، فهنا
        دور لا يحملها ومسند على فرع، ثم تُضاف له ⇒ 400.
        """
        self._new_module_permission()
        grant_missing_admin_permissions()
        client = APIClient()
        client.force_authenticate(user=self.root)
        # دور لا يحمل core:branch_all، ومسند على فرع (setUp).
        self.assertNotIn("core:branch_all", role_permission_codes(self.sales_role))
        self.assertTrue(UserRole.objects.filter(role=self.sales_role, branch__isnull=False).exists())
        codes = role_permission_codes(self.sales_role)
        response = client.patch(
            f"/api/permissions/roles/{self.sales_role.pk}/",
            {"permission_codes": [*codes, "core:branch_all"]},
            format="json",
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("core:branch_all", str(response.data))

    def test_unchanged_codes_on_a_branch_scoped_role_are_allowed(self):
        """إعادة كتابة القائمة نفسها على دور مسند لفرع تحمل branch_all ⇒ 200.

        الدور القياسي مسند لفرع ويحمل الصلاحية؛ لو عاد حارس «موجودة في
        القائمة» لرفض تعديل أي صلاحية على الدور القياسي في كل شركة.
        """
        self._new_module_permission()
        grant_missing_admin_permissions()
        self.assertTrue(UserRole.objects.filter(role=self.admin_role, branch__isnull=False).exists())
        self.assertIn("core:branch_all", role_permission_codes(self.admin_role))
        client = APIClient()
        client.force_authenticate(user=self.root)
        codes = role_permission_codes(self.admin_role)
        response = client.patch(
            f"/api/permissions/roles/{self.admin_role.pk}/",
            {"permission_codes": codes},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)

    def test_re_adding_by_the_owner_clears_the_removal_mark(self):
        module, permission = self._new_module_permission()
        grant_missing_admin_permissions()
        # كتابة قائمة صلاحيات الدور تمرّ بحارس `core:branch_all`: الدور
        # المسند على فرع لا يحملها. نقل الإسناد للشركة يفتح الكتابة بلا
        # تغيير ما يقيسه التست (إعادة الإضافة تمحو علامة الإزالة).
        UserRole.objects.filter(role=self.admin_role).update(branch=None)
        client = APIClient()
        client.force_authenticate(user=self.root)
        url = f"/api/permissions/roles/{self.admin_role.pk}/"
        without = [code for code in role_permission_codes(self.admin_role) if code != "lab:view"]
        self.assertEqual(client.patch(url, {"permission_codes": without}, format="json").status_code, 200)
        self.assertEqual(
            client.patch(url, {"permission_codes": [*without, "lab:view"]}, format="json").status_code,
            200,
        )
        self.assertFalse(RolePermissionRemoval.objects.filter(role=self.admin_role, permission=permission).exists())
        self.assertTrue(RolePermission.objects.filter(role=self.admin_role, permission=permission).exists())

    def test_post_migrate_receiver_runs_the_backfill(self):
        module, permission = self._new_module_permission()
        _grant_admin_permissions()
        self.assertTrue(RolePermission.objects.filter(role=self.admin_role, permission=permission).exists())
