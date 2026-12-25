"""L-014: حدود إدارية — لوحة Django admin بلا تضييق شركة، ومنح صلاحيات
تجاوز النطاق لدور غير دور المدير.

العيب على الكود:
- `core/services.py` يمنح مدير الشركة `is_staff=True`، و`core/admin.py`
  كان يسجّل Company/Branch/User/FiscalYear/Period بـModelAdmin عادي بلا
  أي تصفية: أي موظف يدخل اللوحة يقرأ صفوف كل الشركات، ومنحه صلاحية
  نموذج واحد يفتحه على الشركات كلها.
- `ADMIN_ONLY_GRANTS` كانت `{reports:view_payroll, permissions:manage}`
  فقط، فمنح `core:manage` أو `core:branch_all`/`branch:all` أو
  `backup:restore` لدور غير دور المدير كان يمرّ.

ما لم يُغيَّر: إلزام المصادقة الثنائية على مالك الشركة. الكود يوثّق
صريحًا (`core/mfa.py::enrollment_required`) أن الإلزام على أدمن الشركة
«اختياري بقرار المالك» — قرار مطبَّق لا عيب، وتغييره يغيّر مسار دخول كل
مالك شركة، فمحله قرار المالك لا هذا الباتش.
"""

from django.contrib.auth.models import Permission as DjangoPermission
from django.test import TestCase, override_settings

from core.admin import CompanyScopedAdmin
from core.models import Branch, User
from permissions.models import Permission, Role, RolePermission
from permissions.services import PermissionEscalation, assign_role, seed_default_roles
from retail.tests import make_company


@override_settings(
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
)
class DjangoAdminCompanyScopeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()
        from core.services import create_company_with_setup
        from core.testing import unique_company_name

        cls.other_company = create_company_with_setup(name=unique_company_name())
        cls.other_branch = cls.other_company.branches.filter(is_main=True).first()
        cls.other_user = User.objects.create_user(
            username="other-company-user",
            password="pass12345",
            company=cls.other_company,
            branch=cls.other_branch,
            is_staff=True,
        )
        # موظف إداري في شركتنا: يفتح اللوحة ولا يجب أن يرى صفوف غيرها.
        cls.staff = User.objects.create_user(
            username="staff-user",
            password="pass12345",
            company=cls.company,
            branch=cls.branch,
            is_staff=True,
            is_superuser=False,
        )
        # صلاحيات Django للوحة فقط (نظام صلاحيات التطبيق منفصل).
        cls.staff.user_permissions.add(
            DjangoPermission.objects.get(codename="view_user"),
            DjangoPermission.objects.get(codename="view_branch"),
        )

    def test_staff_sees_only_own_company_users_in_admin(self):
        self.client.force_login(self.staff)
        resp = self.client.get("/admin/core/user/", {"q": "other-company-user"})

        self.assertEqual(resp.status_code, 200, resp.content)
        rows = list(resp.context_data["cl"].result_list)
        self.assertTrue(rows)
        self.assertTrue(all(user.company_id == self.company.pk for user in rows))

    def test_staff_sees_only_own_company_branches_in_admin(self):
        other_branch = Branch.objects.create(company=self.other_company, name="فرع شركة تانية")
        self.client.force_login(self.staff)
        resp = self.client.get("/admin/core/branch/", {"q": other_branch.name})

        self.assertEqual(resp.status_code, 200, resp.content)
        rows = list(resp.context_data["cl"].result_list)
        self.assertTrue(rows)
        self.assertTrue(all(branch.company_id == self.company.pk for branch in rows))

    def test_superuser_still_sees_every_company(self):
        superuser = User.objects.create_superuser(
            username="root", password="pass12345", company=self.company, branch=self.branch
        )
        superuser.is_staff = True
        superuser.save(update_fields=["is_staff"])
        self.client.force_login(superuser)
        resp = self.client.get("/admin/core/user/", {"q": "other-company-user"})

        self.assertEqual(resp.status_code, 200, resp.content)
        rows = list(resp.context_data["cl"].result_list)
        self.assertIn(self.other_company.pk, {user.company_id for user in rows})


class AdminOnlyGrantTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()
        seed_default_roles(cls.company)
        # مدير مستخدمين غير مدير عام: يملك permissions:manage وليس دور admin.
        manager_role = Role.objects.create(company=cls.company, code="user_admin", name_ar="مدير مستخدمين")
        RolePermission.objects.create(
            role=manager_role, permission=Permission.objects.get(module__code="permissions", action="manage")
        )
        cls.grantor = User.objects.create_user(
            username="grantor", password="pass12345", role=User.Role.VIEWER, company=cls.company, branch=cls.branch
        )
        assign_role(cls.grantor, manager_role, cls.company, cls.branch)
        cls.target = User.objects.create_user(
            username="target", password="pass12345", role=User.Role.VIEWER, company=cls.company, branch=cls.branch
        )
        cls.wide_role = Role.objects.create(company=cls.company, code="wide", name_ar="دور واسع")
        for code in ("core:manage", "core:branch_all", "backup:restore"):
            module_code, action = code.split(":")
            RolePermission.objects.create(
                role=cls.wide_role, permission=Permission.objects.get(module__code=module_code, action=action)
            )

    def test_non_admin_cannot_grant_company_wide_permissions(self):
        with self.assertRaises(PermissionEscalation):
            assign_role(self.target, self.wide_role, self.company, self.branch, actor=self.grantor)

    def test_admin_can_still_grant_them(self):
        admin_role = Role.objects.create(company=self.company, code="wide2", name_ar="دور واسع ٢")
        RolePermission.objects.create(
            role=admin_role, permission=Permission.objects.get(module__code="backup", action="restore")
        )
        assignment = assign_role(self.target, admin_role, self.company, self.branch, actor=self.admin)
        self.assertIsNotNone(assignment.pk)

    def test_user_admin_locks_escalation_fields(self):
        """is_superuser/is_staff/company/groups/user_permissions للعرض فقط."""
        from django.contrib import admin as django_admin

        from core.models import User as CoreUser

        model_admin = django_admin.site._registry[CoreUser]
        for field in ("is_superuser", "is_staff", "company", "groups", "user_permissions"):
            self.assertIn(field, model_admin.readonly_fields, field)

    def test_user_admin_add_is_superuser_only(self):
        """إضافة مستخدم من اللوحة ممنوعة لغير السوبر — مسارها الشاشة المخصصة."""
        from django.contrib import admin as django_admin

        from core.models import User as CoreUser

        model_admin = django_admin.site._registry[CoreUser]
        staff = User.objects.create_user(
            username="plain-staff2", password="pass12345", company=self.company, branch=self.branch, is_staff=True
        )
        self.assertFalse(model_admin.has_add_permission(type("R", (), {"user": staff})()))
        superuser = User.objects.create_superuser(
            username="root2", password="pass12345", company=self.company, branch=self.branch
        )
        self.assertTrue(model_admin.has_add_permission(type("R", (), {"user": superuser})()))

    def test_company_admin_add_and_delete_are_superuser_only(self):
        from django.contrib import admin as django_admin

        from core.models import Company

        model_admin = django_admin.site._registry[Company]
        staff = User.objects.create_user(
            username="plain-staff", password="pass12345", company=self.company, branch=self.branch, is_staff=True
        )
        request = type("R", (), {"user": staff})()
        self.assertFalse(model_admin.has_add_permission(request))
        self.assertFalse(model_admin.has_delete_permission(request))

    def test_ci_check_confirms_every_admin_is_company_scoped(self):
        """حارس CI: التضييق صار مركزيًا على كل الموديلات لا الستة في core.

        قبل ٢٤ ديسمبر كان الحارس يعدّ ١٣٤ تسجيلًا غير مقيّد ويسمح بها
        كتحذير (ratchet). بعد التضييق المركزي (`install_company_scoped_admin`)
        لا تسجيل يفلت منه، فالحارس يشترط عدم وجود تحذير ولا خطأ — وأي
        تسجيل جديد يبقى داخل التضييق تلقائيًا لأنه على صنف ModelAdmin نفسه.
        """
        from django.contrib import admin as django_admin
        from django.core import checks

        self.assertTrue(
            getattr(django_admin.ModelAdmin.get_queryset, "_company_scope_installed", False),
            "التضييق المركزي للوحة الإدارة غير مركّب.",
        )
        results = list(checks.run_checks())
        self.assertEqual([item for item in results if getattr(item, "id", "") == "core.W001"], [])
        self.assertEqual([item for item in results if getattr(item, "id", "") == "core.E001"], [])
        # ونطاقي أنا مُقيَّد فعلاً.
        violations = [
            model._meta.label
            for model, model_admin in django_admin.site._registry.items()
            if "company" in {field.name for field in model._meta.get_fields()}
            and not isinstance(model_admin, CompanyScopedAdmin)
        ]
        for label in ("core.Company", "core.Branch", "core.User", "core.FiscalYear", "core.Period"):
            self.assertNotIn(label, violations)
