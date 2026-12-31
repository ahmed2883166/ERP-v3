"""حماية حقل الدور ونطاق «كل الفروع».

الثغرتان المترابطتان: حقل role في UserSerializer كان قابلًا للكتابة،
وcan_view_all_branches كانت تعتمد على قيمة مخزّنة (حقل role) بدل
صلاحيات الدور المسندة — فتغيير الحقل وحده يفتح كل فروع الشركة.
"""

from django.test import TestCase
from rest_framework.request import Request
from rest_framework.test import APIClient, APIRequestFactory

from core.models import Branch, User
from core.permissions import branch_from_request, can_view_all_branches
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role, seed_default_roles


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
        password="<redacted>",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(admin, roles["admin"], company, branch)
    return company, branch, admin, roles


class RoleFieldReadOnlyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin, cls.roles = make_company()
        cls.target = User.objects.create_user(
            username="viewer",
            password="<redacted>",
            role=User.Role.VIEWER,
            company=cls.company,
            branch=cls.branch,
        )
        assign_role(cls.target, cls.roles["viewer"], cls.company, cls.branch)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.target.refresh_from_db()

    def test_role_in_user_update_is_rejected_and_unchanged(self):
        """إرسال role في تعديل المستخدم لا يغيّر الدور."""
        response = self.client.patch(f"/api/core/users/{self.target.pk}/", {"role": User.Role.ADMIN}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("role", response.json())
        self.target.refresh_from_db()
        self.assertEqual(self.target.role, User.Role.VIEWER)

    def test_role_in_full_update_is_rejected(self):
        """PUT بنموذج كامل فيه role=admin يُرفض والدور يبقى كما هو."""
        body = {
            "username": self.target.username,
            "first_name": "اسم",
            "role": User.Role.ADMIN,
        }
        response = self.client.put(f"/api/core/users/{self.target.pk}/", body, format="json")
        self.assertEqual(response.status_code, 400)
        self.target.refresh_from_db()
        self.assertEqual(self.target.role, User.Role.VIEWER)

    def test_unchanged_role_echo_does_not_break_editing(self):
        """الواجهة تعيد إرسال الدور الحالي مع النموذج: التعديل يمر والدور ثابت."""
        body = {"first_name": "محمد", "role": self.target.role}
        response = self.client.patch(f"/api/core/users/{self.target.pk}/", body, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.target.refresh_from_db()
        self.assertEqual(self.target.first_name, "محمد")
        self.assertEqual(self.target.role, User.Role.VIEWER)


class BranchAllFollowsRolePermissionsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin, cls.roles = make_company()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع ثانٍ")

    def _request(self, user, branch_value="all"):
        request = Request(APIRequestFactory().get("/api/core/users/", {"branch": branch_value}))
        request.user = user
        return request

    def test_stored_role_field_alone_grants_no_branches(self):
        """حقل role مضبوط على admin بلا صلاحية الدور لا يفتح كل الفروع."""
        user = User.objects.create_user(
            username="tampered",
            password="<redacted>",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(user, self.roles["viewer"], self.company, self.branch)
        self.assertFalse(can_view_all_branches(user, self.company))
        # طلب «كل الفروع» صراحةً يبقى على فرعه هو.
        self.assertEqual(branch_from_request(self._request(user)).pk, self.branch.pk)

    def test_role_permission_grants_all_branches(self):
        """صاحب صلاحية core:branch_all من دوره يرى كل الفروع."""
        role = Role.objects.create(company=self.company, code="branch_manager", name_ar="مدير فروع")
        permission = Permission.objects.get(module__code="core", action="branch_all")
        RolePermission.objects.create(role=role, permission=permission)
        user = User.objects.create_user(
            username="branch_manager",
            password="<redacted>",
            role=User.Role.VIEWER,
            company=self.company,
            branch=self.branch,
        )
        assign_role(user, role, self.company, self.branch)
        self.assertTrue(can_view_all_branches(user, self.company))
        self.assertIsNone(branch_from_request(self._request(user)))

    def test_company_admin_role_sees_all_branches(self):
        """دور admin الافتراضي (يحمل core:branch_all) يرى كل الفروع."""
        self.assertTrue(can_view_all_branches(self.admin, self.company))

    def test_user_without_assignment_sees_no_branches(self):
        """مستخدم بلا إسناد دور في الشركة لا يملك «كل الفروع» ولو حقل role=admin."""
        user = User.objects.create_user(
            username="unassigned",
            password="<redacted>",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        self.assertFalse(can_view_all_branches(user, self.company))


class CreateUserRoleEscalationTests(TestCase):
    """إنشاء مستخدم بدور: يحتاج permissions:manage وصلاحيات لا تتجاوز المُنشئ."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin, cls.roles = make_company()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def _limited_manager(self, with_perm_manage=True):
        role = Role.objects.create(company=self.company, code="limited_manager", name_ar="مدير محدود")
        wanted = [("core", "manage"), ("core", "view")]
        if with_perm_manage:
            wanted.append(("permissions", "manage"))
        for module, action in wanted:
            RolePermission.objects.create(
                role=role, permission=Permission.objects.get(module__code=module, action=action)
            )
        user = User.objects.create_user(
            username="limited",
            password="<redacted>",
            role=User.Role.VIEWER,
            company=self.company,
            branch=self.branch,
        )
        assign_role(user, role, self.company, self.branch)
        return user

    def test_create_with_higher_role_is_forbidden(self):
        """دور أعلى من صلاحيات المُنشئ = 403 ولا يُنشأ المستخدم."""
        self.client.force_authenticate(user=self._limited_manager())
        response = self.client.post(
            "/api/core/users/",
            {"username": "newadmin", "password": "Secret-123-x", "role": User.Role.ADMIN},
            format="json",
        )
        self.assertEqual(response.status_code, 403, response.content)
        self.assertFalse(User.objects.filter(username="newadmin").exists())

    def test_create_with_role_requires_permissions_manage(self):
        """بلا permissions:manage لا يُنشأ مستخدم بدور أصلًا."""
        self.client.force_authenticate(user=self._limited_manager(with_perm_manage=False))
        response = self.client.post(
            "/api/core/users/",
            {"username": "newviewer", "password": "Secret-123-x", "role": User.Role.VIEWER},
            format="json",
        )
        self.assertEqual(response.status_code, 403, response.content)
        self.assertFalse(User.objects.filter(username="newviewer").exists())

    def test_create_with_allowed_role_succeeds(self):
        """دور مسموح (viewer) من مدير كامل الصلاحيات = 201."""
        response = self.client.post(
            "/api/core/users/",
            {"username": "newviewer", "password": "Secret-123-x", "role": User.Role.VIEWER},
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(User.objects.get(username="newviewer").role, User.Role.VIEWER)

    def test_create_without_role_keeps_default(self):
        """بلا role: المستخدم يُنشأ بالافتراضي كما كان."""
        response = self.client.post(
            "/api/core/users/",
            {"username": "norole", "password": "Secret-123-x"},
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(User.objects.get(username="norole").role, User.Role.VIEWER)
