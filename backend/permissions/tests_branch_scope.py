"""صلاحيات الفروع: الأدوار العامة + أدوار الفرع النشط فقط.

المشكلة قبل الإصلاح: get_user_permissions كانت تجمع أدوار المستخدم كلها
على كل الفروع، فمستخدم في الفرع الأول وعنده دور مخصص للفرع الثاني كان
يأخد صلاحيات ذلك الدور وهو شغال في الفرع الأول.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import Branch, User
from core.services import create_company_with_setup
from modules.services import activate_activity, activate_core_modules
from permissions.models import Permission, Role, UserRole
from permissions.services import ALL_BRANCHES, assign_role, get_user_permissions, seed_default_roles


def make_company():
    company = create_company_with_setup(name="شركة الفروع")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "retail")
    roles = seed_default_roles(company)
    main = company.branches.filter(is_main=True).first()
    second = Branch.objects.create(company=company, name="فرع ثانٍ")
    return company, main, second, roles


def make_user(username, company, branch, legacy="viewer"):
    return User.objects.create_user(
        username=username,
        password="pass1234",
        role=legacy,
        company=company,
        branch=branch,
    )


def make_role(company, code, name_ar, pairs):
    """دور مخصص بصلاحيات محددة [(module, action), ...]."""
    role = Role.objects.create(company=company, code=code, name_ar=name_ar)
    for module_code, action in pairs:
        perm = Permission.objects.get(module__code=module_code, action=action)
        role.role_permissions.create(permission=perm)
    return role


class BranchScopedPermissionTests(TestCase):
    def setUp(self):
        self.company, self.main, self.second, self.roles = make_company()

    def _client(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def test_two_roles_on_two_branches_stay_apart(self):
        """مستخدم بدورين على فرعين: كل فرع ياخد دور فرعه بس."""
        user = make_user("two_branches", self.company, self.main)
        assign_role(user, self.roles["sales"], self.company, self.main)
        assign_role(user, self.roles["accountant"], self.company, self.second)

        in_main = get_user_permissions(user, self.company)
        self.assertIn("retail:create", in_main)
        self.assertNotIn("accounting:post", in_main)
        self.assertNotIn("tax:manage", in_main)

        in_second = get_user_permissions(user, self.company, self.second)
        self.assertIn("accounting:post", in_second)
        self.assertIn("tax:manage", in_second)
        self.assertNotIn("retail:create", in_second)

        # «كل الفروع» (مدير/‏branch:all) هو النطاق الوحيد الذي يجمع الاثنين.
        everywhere = get_user_permissions(user, self.company, ALL_BRANCHES)
        self.assertIn("retail:create", everywhere)
        self.assertIn("accounting:post", everywhere)

    def test_company_wide_role_counts_in_every_branch(self):
        """دور بلا فرع = عام للشركة، بيتحسب في أي فرع."""
        user = make_user("auditor", self.company, self.main)
        auditor = make_role(self.company, "auditor", "مراجع", [("tax", "manage"), ("core", "view")])
        assign_role(user, auditor, self.company, None)

        for scope in (self.main, self.second, ALL_BRANCHES):
            perms = get_user_permissions(user, self.company, scope)
            self.assertIn("tax:manage", perms, scope)

    def test_user_without_active_branch_gets_company_wide_roles_only(self):
        """بلا فرع نشط: الأدوار العامة بس، وأدوار الفروع ما تتحسبش."""
        user = make_user("no_branch", self.company, None)
        assign_role(user, self.roles["sales"], self.company, self.main)
        auditor = make_role(self.company, "auditor", "مراجع", [("tax", "manage")])
        assign_role(user, auditor, self.company, None)

        perms = get_user_permissions(user, self.company)
        self.assertEqual(perms, {"tax:manage"})

    def test_branch_all_holder_is_not_branch_limited(self):
        """صاحب core:branch_all غير مقيد بفرع: أدواره كلها تتحسب في أي فرع."""
        user = make_user("branch_manager", self.company, self.main)
        manager = make_role(
            self.company,
            "branch_manager",
            "مدير فروع",
            [("core", "view"), ("core", "branch_all")],
        )
        assign_role(user, manager, self.company, self.main)
        assign_role(user, self.roles["sales"], self.company, self.second)

        self.assertIn("core:branch_all", get_user_permissions(user, self.company))
        in_second = get_user_permissions(user, self.company, self.second)
        self.assertIn("retail:create", in_second)
        self.assertIn("core:branch_all", in_second)

    def test_setup_admin_keeps_every_permission_in_another_branch(self):
        """مالك الشركة: دوره مسند للفرع الرئيسي عند الإنشاء — ما يفقدش صلاحياته في فرع تاني."""
        admin = make_user("owner", self.company, self.main, legacy="admin")
        assign_role(admin, self.roles["admin"], self.company, self.main)

        in_second = get_user_permissions(admin, self.company, self.second)
        self.assertIn("accounting:post", in_second)
        self.assertIn("core:branch_all", in_second)

    def test_me_endpoint_is_branch_scoped(self):
        """الواجهة بتقرأ صلاحياتها من /permissions/me/ — لازم تكون بنفس نطاق الفرع."""
        user = make_user("ui_user", self.company, self.main)
        assign_role(user, self.roles["sales"], self.company, self.main)
        assign_role(user, self.roles["accountant"], self.company, self.second)

        resp = self._client(user).get("/api/permissions/me/")
        self.assertEqual(resp.status_code, 200, resp.content)
        perms = set(resp.data["permissions"])
        self.assertIn("retail:create", perms)
        self.assertNotIn("accounting:post", perms)

    def test_me_distinguishes_company_permissions_from_branch_permissions(self):
        user = make_user("ui_scope", self.company, self.main)
        local = make_role(self.company, "local_hr", "محلي", [("core", "view"), ("hr", "edit")])
        overall = make_role(self.company, "global_hr", "عام", [("hr", "delete")])
        assign_role(user, local, self.company, self.main)
        assign_role(user, overall, self.company)

        response = self._client(user).get("/api/permissions/me/")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertIn("hr:edit", response.data["permissions"])
        self.assertNotIn("hr:edit", response.data["company_permissions"])
        self.assertIn("hr:delete", response.data["company_permissions"])

    def test_other_branch_role_does_not_open_its_module(self):
        """دور مسند لفرع آخر ما يفتحش مساراته على الفرع النشط (403)."""
        user = make_user("mismatch", self.company, self.main)
        assign_role(user, self.roles["accountant"], self.company, self.second)
        client = self._client(user)

        # accountant وحده معاه permissions:view
        resp = client.get("/api/permissions/roles/")
        self.assertEqual(resp.status_code, 403, resp.content)

        # نفس الإسناد على فرعه يفتحها
        UserRole.objects.filter(user=user).update(branch=self.main)
        resp = client.get("/api/permissions/roles/")
        self.assertEqual(resp.status_code, 200, resp.content)
