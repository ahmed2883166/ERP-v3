"""حقل is_superuser في بطاقة المستخدم: للقراءة فقط، وواجهة الشركات تحتاجه (FE-05).

الشاشة تعرض مفتاح «منع اعتماد المنشئ» للمشرف العام وحده، فتحتاج أن تعرف
من هو. الحقل يُقرأ في /auth/me/ ولا يُكتب: تعديل بطاقة المستخدم لا يرقّي
أحدًا إلى مشرف عام (الترقية تبقى في createsuperuser / الإدارة).
"""

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from permissions.services import assign_role, seed_default_roles
from retail.tests import make_company


class UserSuperuserFlagTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()

    def setUp(self):
        self.client = APIClient()

    def test_me_reports_the_flag_for_a_company_admin(self):
        self.client.force_authenticate(user=self.admin)
        resp = self.client.get("/api/auth/me/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIs(resp.data["is_superuser"], False)

    def test_me_reports_true_for_a_superuser(self):
        root = User.objects.create_superuser(username="root-flag", password="x")
        self.client.force_authenticate(user=root)
        resp = self.client.get("/api/auth/me/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIs(resp.data["is_superuser"], True)

    def test_user_patch_cannot_promote_to_superuser(self):
        self.client.force_authenticate(user=self.admin)
        resp = self.client.patch(
            f"/api/core/users/{self.admin.pk}/",
            {"is_superuser": True},
            format="json",
        )
        self.assertIn(resp.status_code, (200, 400), resp.content)
        self.admin.refresh_from_db()
        self.assertFalse(self.admin.is_superuser)

    def test_roles_are_still_assigned_normally(self):
        """الحقل الجديد لا يغيّر مسار إسناد الأدوار."""
        roles = seed_default_roles(self.company)
        user = User.objects.create_user(username="acc-flag", password="x", company=self.company)
        assign_role(user, roles["accountant"], self.company, self.branch)
        self.client.force_authenticate(user=user)
        resp = self.client.get("/api/auth/me/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIs(resp.data["is_superuser"], False)
