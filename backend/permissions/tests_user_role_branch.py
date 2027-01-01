"""إسناد الدور لكل فرع، وحارسا فرع الإسناد وحذف الفرع.

بند أ (متوسط): قيد التفرّد في UserRole كان (user, role, company) بلا فرع،
وassign_role تبني get_or_create بنفس المفاتيح — فإسناد الدور نفسه لفرع آخر
يرجّع الإسناد القديم ويكمل بلا أي خطأ، والفرع الجديد يُهمل بصمت.

بند ب (عالي): فرع الإسناد كان SET_NULL، وحساب الصلاحيات يعدّ الإسناد بلا فرع
عامًّا على الشركة كلها — فحذف فرع كان يجعل مدير الفرع شغّالًا في كل الفروع
بصمت.

بند ج (عالي): تحقق المسلسل كان يتأكد أن الفرع من نفس الشركة فقط، لا أنه داخل
نطاق الفاعل — فمدير فرع يملك صلاحية الإسناد يسند دورًا في فرع آخر، أو بلا فرع
(= كل الفروع).
"""

from django.db.models import RestrictedError
from django.test import TestCase
from rest_framework.test import APIClient

from core.models import Branch, User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.models import Permission, Role, RolePermission, UserRole
from permissions.services import (
    PermissionEscalation,
    assign_role,
    get_user_permissions,
    seed_default_roles,
)

PASSWORD = "Secret-123-x"


def make_company():
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    main = company.branches.filter(is_main=True).first()
    second = Branch.objects.create(company=company, name="فرع ثانٍ")
    admin = User.objects.create_user(
        username="admin",
        password=PASSWORD,
        role=User.Role.ADMIN,
        company=company,
        branch=main,
    )
    assign_role(admin, roles["admin"], company, main)
    return company, main, second, admin, roles


def make_role(company, code, name_ar, pairs):
    role = Role.objects.create(company=company, code=code, name_ar=name_ar)
    for module_code, action in pairs:
        RolePermission.objects.create(
            role=role,
            permission=Permission.objects.get(module__code=module_code, action=action),
        )
    return role


def make_user(username, company, branch, legacy="viewer"):
    return User.objects.create_user(
        username=username,
        password=PASSWORD,
        role=legacy,
        company=company,
        branch=branch,
    )


class PerBranchAssignmentTests(TestCase):
    """بند أ: الفرع جزء من هوية الإسناد، لا يُبتلع في إسناد فرع آخر."""

    def setUp(self):
        self.company, self.main, self.second, self.admin, self.roles = make_company()
        self.clerk = make_user("clerk", self.company, self.main)
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def test_same_role_in_another_branch_creates_its_own_assignment(self):
        first = assign_role(self.clerk, self.roles["viewer"], self.company, self.main)
        second = assign_role(self.clerk, self.roles["viewer"], self.company, self.second)

        self.assertNotEqual(first.pk, second.pk)
        self.assertEqual(first.branch_id, self.main.pk)
        self.assertEqual(second.branch_id, self.second.pk)
        self.assertEqual(
            UserRole.objects.filter(user=self.clerk, role=self.roles["viewer"]).count(),
            2,
        )
        # الفرع الثاني صار له دور فعلي، لا إسناد مبتلَع.
        in_second = get_user_permissions(self.clerk, self.company, self.second)
        # بند ٢٦: «مشاهدة فقط» لم يبقَ له audit:view، فالعلامة على أن الإسناد
        # صار فعليًا صلاحية عرض عادية بدلًا منه.
        self.assertIn("partners:view", in_second)
        self.assertNotIn("audit:view", in_second)
        self.assertNotIn("accounting:post", in_second)

    def test_same_branch_assignment_stays_idempotent(self):
        first = assign_role(self.clerk, self.roles["viewer"], self.company, self.main)
        again = assign_role(self.clerk, self.roles["viewer"], self.company, self.main)

        self.assertEqual(first.pk, again.pk)
        self.assertEqual(UserRole.objects.filter(user=self.clerk).count(), 1)

    def test_company_wide_assignment_coexists_with_branch_assignment(self):
        """الفرع NULL قيد مستقل: إسناد عام + إسناد فرع لنفس الدور مسموحان."""
        company_wide = assign_role(self.clerk, self.roles["viewer"], self.company, None)
        on_branch = assign_role(self.clerk, self.roles["viewer"], self.company, self.main)

        self.assertNotEqual(company_wide.pk, on_branch.pk)
        self.assertIsNone(company_wide.branch_id)
        self.assertEqual(on_branch.branch_id, self.main.pk)

    def test_api_creates_assignment_in_another_branch(self):
        assign_role(self.clerk, self.roles["viewer"], self.company, self.main)

        response = self.client.post(
            "/api/permissions/user-roles/",
            {"user": self.clerk.pk, "role": self.roles["viewer"].pk, "branch": self.second.pk},
            format="json",
        )

        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(
            UserRole.objects.filter(user=self.clerk, role=self.roles["viewer"]).count(),
            2,
        )
        self.assertTrue(
            UserRole.objects.filter(user=self.clerk, role=self.roles["viewer"], branch=self.second).exists()
        )

    def test_api_refuses_duplicate_assignment_in_same_branch(self):
        assign_role(self.clerk, self.roles["viewer"], self.company, self.main)

        response = self.client.post(
            "/api/permissions/user-roles/",
            {"user": self.clerk.pk, "role": self.roles["viewer"].pk, "branch": self.main.pk},
            format="json",
        )

        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("مسند بالفعل", str(response.data["branch"]))
        self.assertEqual(
            UserRole.objects.filter(user=self.clerk, role=self.roles["viewer"]).count(),
            1,
        )


class BranchDeleteGuardTests(TestCase):
    """بند ب: حذف فرع له إسنادات أدوار ممنوع — وإلا صارت أدوارهم عامة."""

    def setUp(self):
        self.company, self.main, self.second, self.admin, self.roles = make_company()
        self.manager = make_user("branch_manager", self.company, self.second, legacy="viewer")
        self.assignment = assign_role(self.manager, self.roles["viewer"], self.company, self.second)
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def test_model_delete_is_refused(self):
        with self.assertRaises(PermissionEscalation):
            self.second.delete()
        self.assertTrue(Branch.objects.filter(pk=self.second.pk).exists())
        # الإسناد كما هو: لم يُفرَّغ فرعه فيصير عامًّا.
        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.branch_id, self.second.pk)

    def test_api_delete_returns_403_with_clear_message(self):
        response = self.client.delete(f"/api/core/branches/{self.second.pk}/")

        self.assertEqual(response.status_code, 403, response.content)
        self.assertIn("إسناد دور", str(response.data["detail"]))
        self.assertTrue(Branch.objects.filter(pk=self.second.pk).exists())

    def test_queryset_delete_is_blocked_by_restrict(self):
        """الحارس في النموذج لا يغطي الحذف الجماعي؛ قيد RESTRICT يغطيه."""
        with self.assertRaises(RestrictedError):
            Branch.objects.filter(pk=self.second.pk).delete()
        self.assertTrue(Branch.objects.filter(pk=self.second.pk).exists())

    def test_branch_without_assignments_can_be_deleted(self):
        empty = Branch.objects.create(company=self.company, name="فرع بلا إسنادات")

        response = self.client.delete(f"/api/core/branches/{empty.pk}/")

        self.assertEqual(response.status_code, 204, response.content)
        self.assertFalse(Branch.objects.filter(pk=empty.pk).exists())


class AssignmentScopeTests(TestCase):
    """بند ج: الإسناد داخل فروع الفاعل، والبلا فرع يحتاج صلاحية كل الفروع."""

    def setUp(self):
        self.company, self.main, self.second, self.admin, self.roles = make_company()
        self.target_role = make_role(self.company, "auditor_x", "مدقق", [("audit", "view")])
        self.manager_role = make_role(
            self.company,
            "branch_manager",
            "مدير فرع",
            [
                ("core", "view"),
                ("permissions", "view"),
                ("permissions", "manage"),
                ("audit", "view"),
            ],
        )
        self.manager = make_user("branch_manager", self.company, self.main)
        assign_role(self.manager, self.manager_role, self.company, self.main)
        self.clerk = make_user("clerk", self.company, self.main)
        self.client = APIClient()
        self.client.force_authenticate(user=self.manager)

    def _post(self, **payload):
        return self.client.post("/api/permissions/user-roles/", payload, format="json")

    def test_branch_manager_can_assign_in_own_branch(self):
        response = self._post(user=self.clerk.pk, role=self.target_role.pk, branch=self.main.pk)

        self.assertEqual(response.status_code, 201, response.content)
        self.assertTrue(UserRole.objects.filter(user=self.clerk, role=self.target_role, branch=self.main).exists())

    def test_branch_manager_cannot_assign_in_another_branch(self):
        response = self._post(user=self.clerk.pk, role=self.target_role.pk, branch=self.second.pk)

        self.assertEqual(response.status_code, 403, response.content)
        self.assertIn("خارج فرعك", str(response.data["detail"]))
        self.assertFalse(UserRole.objects.filter(user=self.clerk, role=self.target_role).exists())

    def test_branch_manager_cannot_assign_company_wide(self):
        """بلا فرع = صلاحيات في كل الفروع، فلا يكفي فرع الفاعل."""
        response = self._post(user=self.clerk.pk, role=self.target_role.pk)

        self.assertEqual(response.status_code, 403, response.content)
        self.assertIn("كل الفروع", str(response.data["detail"]))
        self.assertFalse(UserRole.objects.filter(user=self.clerk, role=self.target_role).exists())

    def test_service_guard_blocks_out_of_scope_assignment(self):
        with self.assertRaises(PermissionEscalation):
            assign_role(self.clerk, self.target_role, self.company, self.second, actor=self.manager)
        with self.assertRaises(PermissionEscalation):
            assign_role(self.clerk, self.target_role, self.company, None, actor=self.manager)
        self.assertFalse(UserRole.objects.filter(user=self.clerk).exists())

    def test_all_branches_holder_assigns_anywhere(self):
        """حامل core:branch_all يسند في أي فرع وبلا فرع."""
        boss_role = make_role(
            self.company,
            "ops_boss",
            "مدير عمليات",
            [
                ("core", "view"),
                ("core", "branch_all"),
                ("permissions", "view"),
                ("permissions", "manage"),
                ("audit", "view"),
            ],
        )
        boss = make_user("ops_boss", self.company, self.main)
        assign_role(boss, boss_role, self.company, self.main)
        client = APIClient()
        client.force_authenticate(user=boss)

        other_branch = client.post(
            "/api/permissions/user-roles/",
            {"user": self.clerk.pk, "role": self.target_role.pk, "branch": self.second.pk},
            format="json",
        )
        company_wide = client.post(
            "/api/permissions/user-roles/",
            {"user": self.clerk.pk, "role": self.target_role.pk},
            format="json",
        )

        self.assertEqual(other_branch.status_code, 201, other_branch.content)
        self.assertEqual(company_wide.status_code, 201, company_wide.content)
