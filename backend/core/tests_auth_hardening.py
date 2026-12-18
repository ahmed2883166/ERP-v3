"""تقوية المصادقة: إبطال التوكن عند الخروج، وحد محاولات الدخول مع حظر مؤقت متصاعد."""

import importlib
from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from audit.models import AuditLog
from core import login_security
from core.models import LoginThrottle, User
from core.services import create_company_with_setup
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles

LOGIN = "/api/auth/login/"


def _post(client, username, password, ip="10.0.0.1"):
    return client.post(LOGIN, {"username": username, "password": password}, format="json", REMOTE_ADDR=ip)


class LogoutTests(TestCase):
    def test_token_dead_after_logout(self):
        User.objects.create_user(username="u1", password="pass1234", role=User.Role.ADMIN)
        client = APIClient()
        token = _post(client, "u1", "pass1234").data["token"]
        client.credentials(HTTP_AUTHORIZATION=f"Token {token}")
        self.assertEqual(client.get("/api/auth/me/").status_code, 200)
        self.assertEqual(client.post("/api/auth/logout/").status_code, 204)
        self.assertEqual(client.get("/api/auth/me/").status_code, 401)
        # إعادة الدخول تصدر توكنًا جديدًا يعمل
        fresh = _post(APIClient(), "u1", "pass1234").data["token"]
        self.assertNotEqual(fresh, token)

    def test_logout_requires_authentication(self):
        self.assertEqual(APIClient().post("/api/auth/logout/").status_code, 401)


class LoginThrottleTests(TestCase):
    def setUp(self):
        cache.clear()
        self.company = create_company_with_setup(name="ش")
        self.user = User.objects.create_user(
            username="ali", password="pass1234", role=User.Role.ADMIN, company=self.company
        )
        self.client = APIClient()

    def _fail(self, n, username="ali", ip="10.0.0.1"):
        return [_post(self.client, username, "wrong", ip).status_code for _ in range(n)]

    def test_normal_login_unaffected(self):
        self.assertEqual(_post(self.client, "ali", "pass1234").status_code, 200)
        self.assertFalse(LoginThrottle.objects.filter(failures__gt=0).exists())

    def test_few_failures_then_correct_login_still_works(self):
        self.assertEqual(self._fail(4), [400] * 4)
        self.assertEqual(_post(self.client, "ali", "pass1234").status_code, 200)

    def test_repeated_failures_lock_and_correct_password_rejected_while_locked(self):
        self.assertEqual(self._fail(5), [400] * 5)
        resp = _post(self.client, "ali", "pass1234")
        self.assertEqual(resp.status_code, 429)
        self.assertGreater(int(resp["Retry-After"]), 0)

    def test_lock_lifts_after_time_and_correct_account_logs_in(self):
        self._fail(5)
        self.assertEqual(_post(self.client, "ali", "pass1234").status_code, 429)
        later = timezone.now() + timedelta(seconds=301)
        with mock.patch("core.login_security.timezone.now", return_value=later):
            self.assertEqual(_post(self.client, "ali", "pass1234").status_code, 200)

    def test_lock_escalates_but_is_never_permanent(self):
        base = timezone.now()
        durations = []
        t = base
        for _ in range(5):
            with mock.patch("core.login_security.timezone.now", return_value=t):
                self._fail(5)
                row = LoginThrottle.objects.get(scope="account", key=login_security._keys("ali", "")[0][1])
                durations.append(int((row.locked_until - t).total_seconds()))
            t = row.locked_until + timedelta(seconds=1)
        self.assertEqual(durations, [300, 900, 3600, 3600, 3600])  # تصاعد ثم سقف
        with mock.patch("core.login_security.timezone.now", return_value=t):
            self.assertEqual(_post(self.client, "ali", "pass1234").status_code, 200)

    def test_ip_limit_blocks_spraying_across_accounts(self):
        for i in range(20):
            _post(self.client, f"ghost{i}", "x", "10.9.9.9")
        self.assertEqual(_post(self.client, "ali", "pass1234", "10.9.9.9").status_code, 429)
        # IP آخر: الحساب الشرعي لم يُحظر
        self.assertEqual(_post(self.client, "ali", "pass1234", "10.1.1.1").status_code, 200)

    def test_account_lock_applies_from_any_ip_and_other_accounts_unaffected(self):
        User.objects.create_user(username="sara", password="pass1234", role=User.Role.ADMIN)
        self._fail(5, "ali", "10.0.0.1")
        self.assertEqual(_post(self.client, "ali", "pass1234", "10.0.0.2").status_code, 429)
        self.assertEqual(_post(self.client, "sara", "pass1234", "10.0.0.2").status_code, 200)

    def test_unknown_username_is_throttled_too(self):
        self.assertEqual(self._fail(5, "nobody"), [400] * 5)
        self.assertEqual(_post(self.client, "nobody", "x").status_code, 429)

    def test_success_resets_account_counter(self):
        self._fail(4)
        _post(self.client, "ali", "pass1234")
        self.assertEqual(self._fail(4), [400] * 4)

    def test_events_audited_without_password(self):
        self._fail(5)
        _post(self.client, "ali", "pass1234")  # blocked attempt
        events = list(AuditLog.objects.filter(resource_type="login_security").values_list("details", flat=True))
        names = [e["event"] for e in events]
        self.assertEqual(names.count("login_failed"), 5)
        self.assertIn("login_locked", names)
        self.assertIn("login_blocked_attempt", names)
        self.assertNotIn("wrong", str(events))
        self.assertNotIn("pass1234", str(events))
        self.assertTrue(all(e["ip"] == "10.0.0.1" for e in events))

    def test_suspicious_success_after_failures_audited(self):
        self._fail(3)
        self.assertEqual(_post(self.client, "ali", "pass1234").status_code, 200)
        self.assertTrue(
            AuditLog.objects.filter(
                resource_type="login_security", details__event="login_success_after_failures"
            ).exists()
        )

    def test_password_reset_by_email_clears_account_lock(self):
        self._fail(5)
        login_security.clear_account("ali")
        self.assertEqual(_post(self.client, "ali", "pass1234").status_code, 200)

    @override_settings(LOGIN_ACCOUNT_MAX_FAILURES=2)
    def test_thresholds_configurable(self):
        self._fail(2)
        self.assertEqual(_post(self.client, "ali", "pass1234").status_code, 429)


class LoginThrottleFailClosedAndSharedTests(TestCase):
    def setUp(self):
        cache.clear()
        User.objects.create_user(username="ali", password="pass1234", role=User.Role.ADMIN)
        self.client = APIClient()

    def test_counter_check_failure_rejects_even_correct_password(self):
        with mock.patch("core.login_security.check_locked", side_effect=RuntimeError("store down")):
            resp = _post(self.client, "ali", "pass1234")
        self.assertEqual(resp.status_code, 503)
        self.assertNotIn("token", resp.data)

    def test_counter_record_failure_does_not_silently_allow(self):
        with mock.patch("core.login_security.record_failure", side_effect=RuntimeError("store down")):
            resp = _post(self.client, "ali", "wrong")
        self.assertEqual(resp.status_code, 503)
        self.assertNotIn("token", resp.data)

    def test_counter_state_is_shared_not_per_process(self):
        """العدّاد في قاعدة البيانات المشتركة: عملية جديدة بذاكرة فارغة ترى الحظر نفسه."""
        for _ in range(5):
            _post(self.client, "ali", "wrong")
        # محاكاة عملية worker أخرى: ذاكرة محلية فارغة ووحدة محمّلة من جديد.
        cache.clear()
        importlib.reload(login_security)
        self.assertGreater(login_security.check_locked("ali", "10.0.0.1"), 0)
        self.assertEqual(_post(APIClient(), "ali", "pass1234").status_code, 429)


class MustChangePasswordTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name="شركة")
        activate_core_modules(cls.company)
        roles = seed_default_roles(cls.company)
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.admin = User.objects.create_user(
            username="boss", password="pass1234", role=User.Role.ADMIN, company=cls.company, branch=cls.branch
        )
        assign_role(cls.admin, roles["admin"], cls.company, cls.branch)
        cls.staff = User.objects.create_user(
            username="emp", password="pass1234", role=User.Role.ADMIN, company=cls.company, branch=cls.branch
        )
        assign_role(cls.staff, roles["admin"], cls.company, cls.branch)

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.staff.refresh_from_db()

    def _client(self, username, password):
        c = APIClient()
        token = _post(c, username, password).data["token"]
        c.credentials(HTTP_AUTHORIZATION=f"Token {token}")
        return c

    def _admin_reset(self, password="Temp#1234"):
        admin = self._client("boss", "pass1234")
        resp = admin.post(f"/api/core/users/{self.staff.pk}/reset-password/", {"password": password}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_admin_reset_sets_flag_and_kills_old_tokens(self):
        old = self._client("emp", "pass1234")
        self.assertEqual(old.get("/api/core/users/").status_code, 200)
        self._admin_reset()
        self.staff.refresh_from_db()
        self.assertTrue(self.staff.must_change_password)
        self.assertEqual(old.get("/api/auth/me/").status_code, 401)

    def test_flagged_user_blocked_everywhere_except_change_password_logout_me(self):
        self._admin_reset()
        emp = self._client("emp", "Temp#1234")
        for path in ("/api/core/users/", "/api/core/branches/", "/api/core/currencies/", "/api/auth/theme/"):
            resp = emp.get(path) if path != "/api/auth/theme/" else emp.patch(path, {"theme": "dark"}, format="json")
            self.assertEqual(resp.status_code, 403, path)
            self.assertEqual(resp.data["detail"].code, "password_change_required", path)
        self.assertEqual(emp.post("/api/core/users/", {}, format="json").status_code, 403)
        self.assertEqual(emp.get("/api/auth/me/").status_code, 200)
        self.assertTrue(emp.get("/api/auth/me/").data["must_change_password"])

    def test_cannot_clear_flag_via_user_endpoints(self):
        self._admin_reset()
        admin = self._client("boss", "pass1234")
        admin.patch(f"/api/core/users/{self.staff.pk}/", {"must_change_password": False}, format="json")
        self.staff.refresh_from_db()
        self.assertTrue(self.staff.must_change_password)

    def test_change_password_passes_then_everything_works(self):
        self._admin_reset()
        emp = self._client("emp", "Temp#1234")
        same = emp.post(
            "/api/auth/change-password/",
            {"current_password": "Temp#1234", "new_password": "Temp#1234"},
            format="json",
        )
        self.assertEqual(same.status_code, 400)
        resp = emp.post(
            "/api/auth/change-password/",
            {"current_password": "Temp#1234", "new_password": "Mine#5678", "confirm_password": "Mine#5678"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertFalse(resp.data["user"]["must_change_password"])
        # التوكن القديم ملغى
        self.assertEqual(emp.get("/api/auth/me/").status_code, 401)
        emp.credentials(HTTP_AUTHORIZATION=f"Token {resp.data['token']}")
        self.assertEqual(emp.get("/api/core/users/").status_code, 200)
        self.staff.refresh_from_db()
        self.assertFalse(self.staff.must_change_password)
        # والمؤقتة لم تعد تدخل
        self.assertEqual(_post(APIClient(), "emp", "Temp#1234").status_code, 400)

    def test_flagged_user_can_logout_and_token_dies(self):
        self._admin_reset()
        emp = self._client("emp", "Temp#1234")
        self.assertEqual(emp.post("/api/auth/logout/").status_code, 204)
        self.assertEqual(emp.get("/api/auth/me/").status_code, 401)

    def test_unflagged_user_unaffected(self):
        boss = self._client("boss", "pass1234")
        self.assertEqual(boss.get("/api/core/users/").status_code, 200)


class AdminCreatedUserMustChangeTests(MustChangePasswordTests):
    """المستخدم الذي ينشئه المدير بكلمة مرور يغيّرها أول دخول."""

    def test_admin_created_user_is_flagged_and_blocked_until_change(self):
        admin = self._client("boss", "pass1234")
        resp = admin.post(
            "/api/core/users/",
            {"username": "newbie", "password": "Init#1234", "role": "viewer", "first_name": "جديد"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertTrue(User.objects.get(username="newbie").must_change_password)
        new = self._client("newbie", "Init#1234")
        self.assertEqual(new.get("/api/core/branches/").status_code, 403)
        done = new.post(
            "/api/auth/change-password/",
            {"current_password": "Init#1234", "new_password": "Mine#5678"},
            format="json",
        )
        self.assertEqual(done.status_code, 200)
        self.assertFalse(User.objects.get(username="newbie").must_change_password)

    def test_setup_wizard_admin_not_flagged(self):
        from django.core.cache import cache

        cache.clear()
        User.objects.all().delete()
        from core.models import Company

        Company.objects.all().delete()
        resp = APIClient().post(
            "/api/setup/",
            {
                "company": {"name": "جديدة", "currency_code": "EGP"},
                # كلمة مرور تجتاز مدققات Django (السياسة الموحدة) — "pass1234"
                # في قائمة الكلمات الشائعة فتُرفض الآن عند الإعداد.
                "admin": {"username": "owner", "password": "Owner-Setup-88x"},
                "activities": [],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertFalse(User.objects.get(username="owner").must_change_password)


class GenericRateLimiterTests(TestCase):
    def test_forgot_password_limiter_failure_rejects_not_silent(self):
        with mock.patch("core.login_security.hit_rate_limit", side_effect=RuntimeError("store down")):
            resp = APIClient().post("/api/auth/forgot-password/", {"identifier": "x"}, format="json")
        self.assertEqual(resp.status_code, 503)

    def test_setup_limiter_failure_rejects_not_silent(self):
        with mock.patch("core.login_security.hit_rate_limit", side_effect=RuntimeError("store down")):
            resp = APIClient().post("/api/setup/", {"company": {}, "admin": {}, "activities": []}, format="json")
        self.assertEqual(resp.status_code, 503)

    def test_counter_shared_across_processes_and_window_expires(self):
        from core.models import RateLimitCounter

        for _ in range(3):
            self.assertFalse(login_security.hit_rate_limit("k", 3, 60))
        cache.clear()
        importlib.reload(login_security)  # عملية أخرى بذاكرة فارغة
        self.assertTrue(login_security.hit_rate_limit("k", 3, 60))
        self.assertEqual(RateLimitCounter.objects.count(), 1)
        later = timezone.now() + timedelta(seconds=61)
        with mock.patch("core.login_security.timezone.now", return_value=later):
            self.assertFalse(login_security.hit_rate_limit("k", 3, 60))
