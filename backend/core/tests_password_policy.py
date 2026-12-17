"""سياسة كلمة المرور: كل مسار يعيّن كلمة مرور يمر بمدققات Django.

الثغرة: خمسة مسارات (إنشاء مستخدم، تغيير كلمة المرور، إعادة تعيينها من
المدير، الاستعادة بالبريد، والإعداد الأول) كانت تفحص الطول (6 أحرف) فقط،
فلا تعمل AUTH_PASSWORD_VALIDATORS أبدًا.

المحمي هنا:
1. كل مسار يعيّن كلمة جديدة يرفض كلمة شائعة/قصيرة/تساوي اسم المستخدم.
2. الحد الأدنى القديم (6 أحرف) باقٍ فوق مدققات Django.
3. الحسابات القائمة لا تُقفل: كلمة المرور القديمة لا تُفحص، والدخول بها
   يعمل، وتغييرها إلى كلمة قوية ينجح.
"""

import datetime

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from core.models import PasswordResetToken, User
from core.tests_branch_scoping import make_company

WEAK = "password"  # في قائمة الكلمات الشائعة
SHORT = "Ab3!x"  # 5 أحرف — أقصر من الحد الأدنى القديم
STRONG = "Qasr-Nile-88x"


class PasswordPolicyChangeTests(TestCase):
    """تغيير المستخدم كلمة مروره بنفسه: POST /api/auth/change-password/"""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()
        cls.user = User.objects.create_user(
            username="clerk-policy",
            password="pass12345",
            role=User.Role.VIEWER,
            company=cls.company,
            branch=cls.branch,
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.user.refresh_from_db()

    def _change(self, new_password, current="pass12345"):
        return self.client.post(
            "/api/auth/change-password/",
            {"current_password": current, "new_password": new_password, "confirm_password": new_password},
            format="json",
        )

    def test_weak_new_password_rejected(self):
        resp = self._change(WEAK)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("شائعة", str(resp.data["detail"]))
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("pass12345"))

    def test_short_new_password_rejected_by_minimum_length(self):
        resp = self._change(SHORT)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("6", str(resp.data["detail"]))

    def test_password_similar_to_username_rejected(self):
        resp = self._change("clerk-policy-2026")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_strong_new_password_accepted(self):
        resp = self._change(STRONG)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(STRONG))

    def test_existing_weak_password_still_logs_in(self):
        """لا إقفال للحسابات القائمة: كلمة قديمة لا تمر بالمدققات تعمل كما هي."""
        legacy = User.objects.create_user(
            username="legacy-weak",
            password="123456",
            role=User.Role.VIEWER,
            company=self.company,
            branch=self.branch,
        )
        client = APIClient()
        resp = client.post(
            "/api/auth/login/",
            {"username": legacy.username, "password": "123456"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)


class PasswordPolicyAdminResetTests(TestCase):
    """إعادة تعيين المدير لكلمة مرور مستخدم: POST /api/core/users/<id>/reset-password/"""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()
        cls.target = User.objects.create_user(
            username="target-reset",
            password="pass12345",
            role=User.Role.VIEWER,
            company=cls.company,
            branch=cls.branch,
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.target.refresh_from_db()

    def test_weak_temporary_password_rejected(self):
        resp = self.client.post(f"/api/core/users/{self.target.pk}/reset-password/", {"password": WEAK}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.target.refresh_from_db()
        self.assertTrue(self.target.check_password("pass12345"))
        self.assertFalse(self.target.must_change_password)

    def test_strong_temporary_password_accepted(self):
        resp = self.client.post(
            f"/api/core/users/{self.target.pk}/reset-password/", {"password": STRONG}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.target.refresh_from_db()
        self.assertTrue(self.target.check_password(STRONG))
        self.assertTrue(self.target.must_change_password)


class PasswordPolicyUserCreateTests(TestCase):
    """إنشاء مستخدم: POST /api/core/users/"""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def _create(self, username, password):
        return self.client.post(
            "/api/core/users/",
            {"username": username, "password": password, "branch": self.branch.pk},
            format="json",
        )

    def test_weak_password_rejected_on_create(self):
        resp = self._create("new-weak", WEAK)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("password", resp.data)
        self.assertFalse(User.objects.filter(username="new-weak").exists())

    def test_short_password_rejected_on_create(self):
        resp = self._create("new-short", SHORT)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("password", resp.data)

    def test_password_equal_to_username_rejected_on_create(self):
        resp = self._create("salary2026", "salary2026")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("password", resp.data)

    def test_strong_password_creates_user(self):
        resp = self._create("new-strong", STRONG)
        self.assertEqual(resp.status_code, 201, resp.content)
        created = User.objects.get(username="new-strong")
        self.assertTrue(created.check_password(STRONG))
        self.assertTrue(created.must_change_password)


class PasswordPolicyEmailResetTests(TestCase):
    """الاستعادة بالبريد: /api/auth/reset-session/ ثم /api/auth/reset-password/"""

    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()
        cls.user = User.objects.create_user(
            username="mail-reset",
            password="pass12345",
            role=User.Role.VIEWER,
            company=cls.company,
            branch=cls.branch,
            email="mail-reset@example.com",
        )

    def setUp(self):
        self.client = APIClient()
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.user.refresh_from_db()

    def _reset_session(self):
        import hashlib
        import secrets

        raw = secrets.token_urlsafe(32)
        PasswordResetToken.objects.create(
            user=self.user,
            token_hash=hashlib.sha256(raw.encode()).hexdigest(),
            expires_at=timezone.now() + datetime.timedelta(hours=1),
        )
        resp = self.client.post("/api/auth/reset-session/", {"token": raw}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.data["reset_session"]

    def test_weak_password_rejected_on_email_reset(self):
        session = self._reset_session()
        resp = self.client.post(
            "/api/auth/reset-password/",
            {"reset_session": session, "new_password": WEAK, "confirm_password": WEAK},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("pass12345"))

    def test_strong_password_accepted_on_email_reset(self):
        session = self._reset_session()
        resp = self.client.post(
            "/api/auth/reset-password/",
            {"reset_session": session, "new_password": STRONG, "confirm_password": STRONG},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(STRONG))
