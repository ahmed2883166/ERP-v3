"""بنود مراجعة 2026-12-14 — الدفعة السادسة: المستخدمون والبريد (14، 15)."""

from unittest.mock import patch

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import Branch, User
from core.services import create_company_with_setup
from modules.services import activate_core_modules
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role, seed_default_roles

PASSWORD = "Str0ng-Pass!2027"


def make_company(name="شركة المستخدمين"):
    company = create_company_with_setup(name=name, currency_code="EGP", country="EG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    admin = User.objects.create_user(
        username="boss", password=PASSWORD, role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(admin, roles["admin"], company, branch)
    return company, branch, admin, roles


class UserBranchGuardTests(TestCase):
    """14: إنشاء مستخدم بلا فرع بحذف الحقل من الطلب."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin, cls.roles = make_company()
        cls.branch2 = Branch.objects.create(company=cls.company, name="فرع ثانٍ")
        role = Role.objects.create(company=cls.company, code="hr_manager", name_ar="مدير موارد بشرية")
        for code in ("core:manage", "core:view"):
            module_code, action = code.split(":")
            RolePermission.objects.create(
                role=role, permission=Permission.objects.get(module__code=module_code, action=action)
            )
        cls.manager = User.objects.create_user(
            username="hr-mgr", password=PASSWORD, role=User.Role.HR, company=cls.company, branch=cls.branch2
        )
        assign_role(cls.manager, role, cls.company, cls.branch2)

    def setUp(self):
        self.client = APIClient()
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.manager.refresh_from_db()

    def _create(self, payload):
        return self.client.post(f"/api/core/users/?company={self.company.id}", payload, format="json")

    def test_branch_manager_cannot_create_a_user_without_a_branch(self):
        self.client.force_authenticate(user=self.manager)
        resp = self._create({"username": "new-user", "password": PASSWORD, "first_name": "جديد"})
        self.assertIn(resp.status_code, (400, 403), resp.content)
        self.assertFalse(User.objects.filter(username="new-user").exists())

    def test_branch_manager_can_create_a_user_in_own_branch(self):
        self.client.force_authenticate(user=self.manager)
        resp = self._create(
            {"username": "own-branch", "password": PASSWORD, "first_name": "جديد", "branch": self.branch2.id}
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(User.objects.get(username="own-branch").branch_id, self.branch2.id)


class DuplicateEmailTests(TestCase):
    """15: بريد مكرر يربك استعادة كلمة المرور (أول مستخدم عشوائي)."""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin, cls.roles = make_company()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def test_creating_a_user_with_an_email_used_elsewhere_is_refused(self):
        User.objects.create_user(
            username="taken", password=PASSWORD, email="shared@example.com", company=self.company, branch=self.branch
        )
        resp = self.client.post(
            f"/api/core/users/?company={self.company.id}",
            {
                "username": "second",
                "password": PASSWORD,
                "first_name": "ثانٍ",
                "email": "SHARED@example.com",
                "branch": self.branch.id,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(User.objects.filter(username="second").exists())

    def test_password_reset_refuses_a_legacy_duplicated_email(self):
        # بيانات قديمة سبقت القيد: حسابان بنفس البريد.
        for username in ("dup1", "dup2"):
            User.objects.create_user(
                username=username,
                password=PASSWORD,
                email="dup@example.com",
                company=self.company,
                branch=self.branch,
                email_verified=True,
            )
        with patch("notifications.services.send_notification_email") as sender:
            resp = APIClient().post("/api/auth/forgot-password/", {"identifier": "dup@example.com"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        sender.assert_not_called()
