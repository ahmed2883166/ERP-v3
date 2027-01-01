"""شاشة المستخدمين تُسند الدور فعلًا + حماية حساب المشرف العام/المدير.

الثغرة الأولى (بند 4): الشاشة كانت تحفظ الدور في حقل User.role وحده، فلا
يُنشأ UserRole؛ الدور المخصص كان يُحفظ بلا إسناد فلا يمنح شيئًا، والصلاحيات
تأتي — إن جاءت — من احتياطي الحقل القديم.

الثغرة الثانية (بند 8): إعادة تعيين كلمة مرور المشرف العام/المدير وإيقافه
وحذفه كانت تمر بصلاحية core:manage وحدها (استيلاء على الحساب أو إغلاقه)،
ولا شيء يمنع حذف أو إيقاف آخر مدير نشط.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.models import Permission, Role, RolePermission, UserRole
from permissions.services import assign_role, get_user_permissions, seed_default_roles

PASSWORD = "Secret-123-x"


def make_company():
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    admin = User.objects.create_user(
        username="admin",
        password=PASSWORD,
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(admin, roles["admin"], company, branch)
    return company, branch, admin, roles


def make_role(company, code, name_ar, pairs):
    role = Role.objects.create(company=company, code=code, name_ar=name_ar)
    for module_code, action in pairs:
        RolePermission.objects.create(
            role=role,
            permission=Permission.objects.get(module__code=module_code, action=action),
        )
    return role


class UserScreenCreatesAssignmentTests(TestCase):
    """بند 4: حفظ الدور من شاشة المستخدمين يُنشئ إسنادًا حقيقيًا."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin, cls.roles = make_company()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def _create(self, **extra):
        body = {"username": "newuser", "password": PASSWORD, "branch": self.branch.pk}
        body.update(extra)
        return self.client.post("/api/core/users/", body, format="json")

    def test_default_role_creates_assignment(self):
        response = self._create(role="accountant")
        self.assertEqual(response.status_code, 201, response.content)
        user = User.objects.get(username="newuser")
        assignment = UserRole.objects.get(user=user, company=self.company)
        self.assertEqual(assignment.role.code, "accountant")
        self.assertEqual(assignment.branch_id, self.branch.pk)
        self.assertIn("accounting:post", get_user_permissions(user, self.company, self.branch))

    def test_custom_role_creates_assignment_and_grants_its_permissions(self):
        role = make_role(self.company, "cashier_x", "أمين خزينة", [("treasury", "view")])
        response = self._create(role="cashier_x")
        self.assertEqual(response.status_code, 201, response.content)
        user = User.objects.get(username="newuser")
        self.assertTrue(UserRole.objects.filter(user=user, role=role, company=self.company).exists())
        # الصلاحيات من الإسناد: صلاحيات الدور المخصص وحده، لا احتياطي الحقل القديم.
        self.assertEqual(get_user_permissions(user, self.company, self.branch), {"treasury:view"})
        # الحقل القديم تسمية فقط: لا يحمل كودًا مخصصًا.
        self.assertEqual(user.role, User.Role.VIEWER)

    def test_unknown_role_code_is_rejected(self):
        response = self._create(role="ghost_role")
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("role", response.data)
        self.assertFalse(User.objects.filter(username="newuser").exists())

    def test_role_of_another_company_is_rejected(self):
        other = create_company_with_setup(name="شركة أخرى", currency_code="EGP", country="EG")
        make_role(other, "foreign_role", "دور شركة أخرى", [("core", "view")])
        response = self._create(role="foreign_role")
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("role", response.data)
        self.assertFalse(User.objects.filter(username="newuser").exists())

    def test_role_above_creator_permissions_is_rejected(self):
        limited = make_role(
            self.company,
            "limited_manager",
            "مدير محدود",
            [("core", "view"), ("core", "manage"), ("permissions", "manage")],
        )
        manager = User.objects.create_user(
            username="limited",
            password=PASSWORD,
            role=User.Role.VIEWER,
            company=self.company,
            branch=self.branch,
        )
        assign_role(manager, limited, self.company, self.branch)
        client = APIClient()
        client.force_authenticate(user=manager)
        response = client.post(
            "/api/core/users/",
            {"username": "newuser", "password": PASSWORD, "role": "accountant", "branch": self.branch.pk},
            format="json",
        )
        self.assertEqual(response.status_code, 403, response.content)
        self.assertFalse(User.objects.filter(username="newuser").exists())

    def test_created_user_exposes_assigned_role(self):
        response = self._create(role="accountant")
        self.assertEqual(response.status_code, 201, response.content)
        detail = self.client.get(f"/api/core/users/{response.data['id']}/")
        self.assertEqual(detail.status_code, 200, detail.content)
        self.assertEqual(
            [row["code"] for row in detail.data["assigned_roles"]],
            ["accountant"],
        )

    def test_role_echo_on_update_is_still_rejected(self):
        """تغيير الدور من بطاقة المستخدم يبقى مرفوضًا — طريقه إسناد الأدوار."""
        response = self._create(role="viewer")
        user_id = response.data["id"]
        response = self.client.patch(f"/api/core/users/{user_id}/", {"role": "admin"}, format="json")
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(UserRole.objects.get(user_id=user_id).role.code, "viewer")


class AdminAccountGuardTests(TestCase):
    """بند 8: حساب المشرف العام/المدير محمي، وآخر مدير لا يُحذف ولا يُوقف."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin, cls.roles = make_company()
        manager_role = make_role(
            cls.company,
            "user_manager",
            "مدير مستخدمين",
            [("core", "view"), ("core", "manage")],
        )
        cls.manager = User.objects.create_user(
            username="manager",
            password=PASSWORD,
            role=User.Role.VIEWER,
            company=cls.company,
            branch=cls.branch,
        )
        assign_role(cls.manager, manager_role, cls.company, cls.branch)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.manager)

    def _second_admin(self, username="admin2"):
        user = User.objects.create_user(
            username=username,
            password=PASSWORD,
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(user, self.roles["admin"], self.company, self.branch)
        return user

    def test_manager_cannot_reset_admin_password(self):
        response = self.client.post(
            f"/api/core/users/{self.admin.pk}/reset-password/",
            {"password": "Other-123-x"},
            format="json",
        )
        self.assertEqual(response.status_code, 403, response.content)
        self.admin.refresh_from_db()
        self.assertFalse(self.admin.check_password("Other-123-x"))

    def test_manager_cannot_deactivate_admin(self):
        response = self.client.patch(f"/api/core/users/{self.admin.pk}/", {"is_active": False}, format="json")
        self.assertEqual(response.status_code, 403, response.content)
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_active)

    def test_manager_cannot_delete_admin(self):
        response = self.client.delete(f"/api/core/users/{self.admin.pk}/")
        self.assertEqual(response.status_code, 403, response.content)
        self.assertTrue(User.objects.filter(pk=self.admin.pk).exists())

    def test_manager_cannot_touch_superuser_account(self):
        root = User.objects.create_user(
            username="root",
            password=PASSWORD,
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
            is_superuser=True,
            is_staff=True,
        )
        reset = self.client.post(
            f"/api/core/users/{root.pk}/reset-password/",
            {"password": "Other-123-x"},
            format="json",
        )
        self.assertEqual(reset.status_code, 403, reset.content)
        delete = self.client.delete(f"/api/core/users/{root.pk}/")
        self.assertEqual(delete.status_code, 403, delete.content)
        self.assertTrue(User.objects.filter(pk=root.pk).exists())

    def test_manager_can_still_manage_ordinary_user(self):
        clerk = User.objects.create_user(
            username="clerk",
            password=PASSWORD,
            role=User.Role.VIEWER,
            company=self.company,
            branch=self.branch,
        )
        assign_role(clerk, self.roles["viewer"], self.company, self.branch)
        reset = self.client.post(
            f"/api/core/users/{clerk.pk}/reset-password/",
            {"password": "Other-123-x"},
            format="json",
        )
        self.assertEqual(reset.status_code, 200, reset.content)
        delete = self.client.delete(f"/api/core/users/{clerk.pk}/")
        self.assertEqual(delete.status_code, 204, delete.content)

    def test_admin_can_reset_another_admin(self):
        second = self._second_admin()
        admin_client = APIClient()
        admin_client.force_authenticate(user=self.admin)
        response = admin_client.post(
            f"/api/core/users/{second.pk}/reset-password/",
            {"password": "Other-123-x"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)

    def test_last_admin_cannot_be_deleted(self):
        admin_client = APIClient()
        admin_client.force_authenticate(user=self.admin)
        response = admin_client.delete(f"/api/core/users/{self.admin.pk}/")
        self.assertEqual(response.status_code, 403, response.content)
        self.assertTrue(User.objects.filter(pk=self.admin.pk).exists())

    def test_last_admin_cannot_be_deactivated(self):
        admin_client = APIClient()
        admin_client.force_authenticate(user=self.admin)
        response = admin_client.patch(f"/api/core/users/{self.admin.pk}/", {"is_active": False}, format="json")
        self.assertEqual(response.status_code, 403, response.content)
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_active)

    def test_admin_can_be_deleted_while_another_admin_remains(self):
        second = self._second_admin()
        admin_client = APIClient()
        admin_client.force_authenticate(user=self.admin)
        response = admin_client.delete(f"/api/core/users/{second.pk}/")
        self.assertEqual(response.status_code, 204, response.content)
        self.assertFalse(User.objects.filter(pk=second.pk).exists())

    def test_superuser_keeps_full_control(self):
        root = User.objects.create_user(
            username="root",
            password=PASSWORD,
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
            is_superuser=True,
            is_staff=True,
        )
        root_client = APIClient()
        root_client.force_authenticate(user=root)
        response = root_client.post(
            f"/api/core/users/{self.admin.pk}/reset-password/",
            {"password": "Other-123-x"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)


class EffectiveAdminGuardTests(TestCase):
    """حارس حساب المدير يرى المدير بالإسناد الصريح لا بحقل الدور القديم.

    كان الحقل القديم (User.role=admin بلا إسناد) يمنح كل الصلاحيات عبر
    _legacy_permissions، فحارس الحساب الذي يفحص الإسناد وحده كان يتركه
    مكشوفًا. بعد هجرة permissions.0017 صار الدور يُسند صراحة، والاحتياطي
    بلا أثر — فالحراسة تتبع الإسناد، والحقل وحده لا يمنح شيئًا.
    """

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin, cls.roles = make_company()
        manager_role = make_role(
            cls.company,
            "user_manager",
            "مدير مستخدمين",
            [("core", "view"), ("core", "manage")],
        )
        cls.manager = User.objects.create_user(
            username="manager",
            password=PASSWORD,
            role=User.Role.VIEWER,
            company=cls.company,
            branch=cls.branch,
        )
        assign_role(cls.manager, manager_role, cls.company, cls.branch)
        # مدير قديم: حقل الدور admin بلا أي إسناد داخل الشركة.
        cls.legacy_admin = User.objects.create_user(
            username="legacy_admin",
            password=PASSWORD,
            role=User.Role.ADMIN,
            company=cls.company,
            branch=cls.branch,
        )
        # مدير بالإسناد الصريح: ما تحوّلت إليه هجرة 0017.
        cls.assigned_admin = User.objects.create_user(
            username="assigned_admin",
            password=PASSWORD,
            role=User.Role.ADMIN,
            company=cls.company,
            branch=cls.branch,
        )
        assign_role(cls.assigned_admin, cls.roles["admin"], cls.company, cls.branch)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.manager)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.assigned_admin.refresh_from_db()
        self.legacy_admin.refresh_from_db()

    def _assigned_admin_client(self):
        client = APIClient()
        client.force_authenticate(user=self.assigned_admin)
        return client

    def test_legacy_field_alone_grants_nothing(self):
        """حقل الدور القديم وحده لا يمنح صلاحية — الصلاحيات بالإسناد فقط."""
        self.assertFalse(UserRole.objects.filter(user=self.legacy_admin).exists())
        self.assertEqual(get_user_permissions(self.legacy_admin, self.company, self.branch), set())
        response = APIClient()
        response.force_authenticate(user=self.legacy_admin)
        self.assertEqual(response.get("/api/audit/logs/", format="json").status_code, 403)

    def test_manager_cannot_reset_assigned_admin_password(self):
        response = self.client.post(
            f"/api/core/users/{self.assigned_admin.pk}/reset-password/",
            {"password": "Other-123-x"},
            format="json",
        )
        self.assertEqual(response.status_code, 403, response.content)
        self.assigned_admin.refresh_from_db()
        self.assertFalse(self.assigned_admin.check_password("Other-123-x"))

    def test_manager_cannot_deactivate_assigned_admin(self):
        response = self.client.patch(f"/api/core/users/{self.assigned_admin.pk}/", {"is_active": False}, format="json")
        self.assertEqual(response.status_code, 403, response.content)
        self.assigned_admin.refresh_from_db()
        self.assertTrue(self.assigned_admin.is_active)

    def test_manager_cannot_delete_assigned_admin(self):
        response = self.client.delete(f"/api/core/users/{self.assigned_admin.pk}/")
        self.assertEqual(response.status_code, 403, response.content)
        self.assertTrue(User.objects.filter(pk=self.assigned_admin.pk).exists())

    def test_manager_can_manage_a_user_who_only_has_the_legacy_field(self):
        """حقل الدور القديم بلا إسناد = مستخدم عادي: إدارة حسابه مسموحة."""
        response = self.client.patch(f"/api/core/users/{self.legacy_admin.pk}/", {"is_active": False}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.legacy_admin.refresh_from_db()
        self.assertFalse(self.legacy_admin.is_active)

    def test_assigned_admin_actor_can_manage_admin_account(self):
        """المدير المسند مدير فعلي فاعلًا أيضًا: يستعيد كلمة مرور مدير آخر."""
        response = self._assigned_admin_client().post(
            f"/api/core/users/{self.admin.pk}/reset-password/",
            {"password": "Other-123-x"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)

    def test_assigned_admin_counts_as_last_active_admin(self):
        """عدّاد «آخر مدير» يرى المدير المسند: لا يبقى مدير نشط غيره."""
        admin_client = self._assigned_admin_client()
        # إيقاف المدير الأول يمر لأن المدير الثاني ما زال نشطًا.
        response = admin_client.patch(f"/api/core/users/{self.admin.pk}/", {"is_active": False}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.admin.refresh_from_db()
        self.assertFalse(self.admin.is_active)
        # صار المدير المسند المدير النشط الوحيد: حذفه مرفوض.
        response = admin_client.delete(f"/api/core/users/{self.assigned_admin.pk}/")
        self.assertEqual(response.status_code, 403, response.content)
        self.assertTrue(User.objects.filter(pk=self.assigned_admin.pk).exists())

    def test_legacy_field_with_assignment_is_not_admin(self):
        """حقل admin مع إسناد فعلي لا يمنح شيئًا: الصلاحيات من الإسناد."""
        demoted = User.objects.create_user(
            username="demoted",
            password=PASSWORD,
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(demoted, self.roles["viewer"], self.company, self.branch)
        self.assertNotIn("core:manage", get_user_permissions(demoted, self.company, self.branch))
        response = self.client.post(
            f"/api/core/users/{demoted.pk}/reset-password/",
            {"password": "Other-123-x"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)


class SoleAdminRecoveryTests(TestCase):
    """استعادة المدير الوحيد: إعادة تعيين كلمة المرور لا تُغلق باب الإدارة."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin, cls.roles = make_company()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def test_sole_active_admin_can_reset_own_password(self):
        self.assertFalse(
            User.objects.filter(company=self.company, is_active=True)
            .exclude(pk=self.admin.pk)
            .filter(is_superuser=True)
            .exists()
        )
        response = self.client.post(
            f"/api/core/users/{self.admin.pk}/reset-password/",
            {"password": "Other-123-x"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.check_password("Other-123-x"))

    def test_sole_active_admin_still_cannot_be_deactivated(self):
        """الاستعادة لا تفتح الباب: الإيقاف والحذف ما زالا محظورين على الأخير."""
        response = self.client.patch(f"/api/core/users/{self.admin.pk}/", {"is_active": False}, format="json")
        self.assertEqual(response.status_code, 403, response.content)
        response = self.client.delete(f"/api/core/users/{self.admin.pk}/")
        self.assertEqual(response.status_code, 403, response.content)
        self.assertTrue(User.objects.filter(pk=self.admin.pk, is_active=True).exists())
