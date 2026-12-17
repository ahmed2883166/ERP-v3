"""انحدار: إيقاف مستخدم يُلغي اعتماداته القائمة نهائيًا.

الرمز القائم كان يعود صالحًا لحظة إعادة التفعيل، لأن الفحص في كل طلب
(is_active) لا يحذف الرمز نفسه. المطلوب هنا: الإيقاف يحذف الرمز والجلسات
وروابط الاستعادة المعلّقة، وإعادة التفعيل لا تحيي أيًّا منها.
"""

import datetime

from django.contrib.sessions.backends.db import SessionStore
from django.contrib.sessions.models import Session
from django.test import TestCase
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from core.models import PasswordResetToken, User
from core.tests_branch_scoping import make_company
from audit.tests_sensitive_settings import make_second_company
from permissions.services import assign_role, seed_default_roles


class DeactivatedUserCredentialTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()
        roles = seed_default_roles(cls.company)
        cls.target = User.objects.create_user(
            username="cashier",
            password="<redacted>",
            role=User.Role.SALES,
            company=cls.company,
            branch=cls.branch,
        )
        assign_role(cls.target, roles["sales"], cls.company, cls.branch)
        cls.token = Token.objects.create(user=cls.target)
        cls.url = f"/api/core/users/{cls.target.pk}/"

    def setUp(self):
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.target.refresh_from_db()

    def _me(self, token_key):
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Token {token_key}")
        return client.get("/api/auth/me/")

    def test_deactivation_revokes_token_and_reactivation_does_not_revive_it(self):
        self.assertEqual(self._me(self.token.key).status_code, 200)

        resp = self.admin_client.patch(self.url, {"is_active": False}, format="json")
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(Token.objects.filter(user=self.target).count(), 0)
        self.assertEqual(self._me(self.token.key).status_code, 401)

        resp = self.admin_client.patch(self.url, {"is_active": True}, format="json")
        self.assertEqual(resp.status_code, 200, resp.data)
        # جوهر العيب: الرمز القديم لا يعود صالحًا بعد إعادة التفعيل.
        self.assertEqual(self._me(self.token.key).status_code, 401)
        self.assertFalse(Token.objects.filter(key=self.token.key).exists())

    def test_login_after_reactivation_issues_a_new_working_token(self):
        self.admin_client.patch(self.url, {"is_active": False}, format="json")
        self.admin_client.patch(self.url, {"is_active": True}, format="json")
        resp = APIClient().post(
            "/api/auth/login/",
            {"username": "cashier", "password": "<redacted>"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        new_token = resp.data["token"]
        self.assertNotEqual(new_token, self.token.key)
        self.assertEqual(self._me(new_token).status_code, 200)

    def test_deactivation_flushes_web_sessions(self):
        store = SessionStore()
        store["_auth_user_id"] = str(self.target.pk)
        store["_auth_user_backend"] = "django.contrib.auth.backends.ModelBackend"
        store["_auth_user_hash"] = self.target.get_session_auth_hash()
        store.create()
        session_key = store.session_key

        resp = self.admin_client.patch(self.url, {"is_active": False}, format="json")
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertFalse(Session.objects.filter(session_key=session_key).exists())

    def test_deactivation_clears_pending_reset_links(self):
        PasswordResetToken.objects.create(
            user=self.target,
            token_hash="a" * 64,
            expires_at=timezone.now() + datetime.timedelta(hours=1),
        )
        self.admin_client.patch(self.url, {"is_active": False}, format="json")
        self.assertFalse(PasswordResetToken.objects.filter(user=self.target).exists())

    def test_deactivation_is_audited(self):
        self.admin_client.patch(self.url, {"is_active": False}, format="json")
        from audit.models import AuditLog

        entry = (
            AuditLog.objects.filter(company=self.company, resource_type="user", object_id=self.target.pk)
            .order_by("-id")
            .first()
        )
        self.assertIsNotNone(entry)
        self.assertEqual(entry.details.get("event"), "credentials_revoked")
        self.assertEqual(entry.details.get("reason"), "user_deactivated")
        self.assertGreaterEqual(entry.details.get("tokens_revoked", 0), 1)

    def test_deactivation_through_any_path_revokes_tokens(self):
        """إيقاف من لوحة الإدارة أو سكربت (حفظ مباشر) يُلغي الرمز أيضًا.

        الحل ليس في واجهة المستخدمين وحدها: الانتقال True ← False على
        النموذج نفسه يُلغي الاعتماد، فأي مسار إيقاف يغطّى.
        """
        self.assertEqual(self._me(self.token.key).status_code, 200)
        self.target.is_active = False
        self.target.save(update_fields=["is_active"])
        self.assertEqual(Token.objects.filter(user=self.target).count(), 0)
        self.target.is_active = True
        self.target.save(update_fields=["is_active"])
        self.assertEqual(self._me(self.token.key).status_code, 401)

    def test_ordinary_profile_edit_does_not_revoke(self):
        """تعديل عادي في البطاقة لا يقطع اعتماد المستخدم."""
        self.target.first_name = "اسم جديد"
        self.target.save(update_fields=["first_name"])
        self.assertTrue(Token.objects.filter(user=self.target).exists())
        self.assertEqual(self._me(self.token.key).status_code, 200)

    def test_another_company_admin_cannot_deactivate_this_user(self):
        other_company, other_branch, other_user = make_second_company()
        client = APIClient()
        client.force_authenticate(user=other_user)
        resp = client.patch(self.url, {"is_active": False}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        self.target.refresh_from_db()
        self.assertTrue(self.target.is_active)
        self.assertTrue(Token.objects.filter(user=self.target).exists())
