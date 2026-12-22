"""بنود مراجعة ٢٢ ديسمبر في المصادقة الثنائية: عدّاد ذرّي، فحص الحظر، IP، حجز الدخول."""

from __future__ import annotations

from django.test import TestCase
from rest_framework.test import APIClient

from audit.models import AuditLog
from core import login_security, mfa
from core.models import LoginThrottle, MfaChallenge, MfaDevice
from core.services import create_company_with_setup
from core.tests_mfa import PASSWORD, code_at, enroll, make_user

LOGIN = "/api/auth/login/"


class ChallengeAttemptCounterTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="ش")
        self.user = make_user("u-attempts", company=self.company)
        self.device, self.codes = enroll(self.user)
        _challenge, self.token = mfa.create_challenge(self.user, ip="10.0.0.9")

    def _row(self):
        return MfaChallenge.objects.get(token_hash=mfa._challenge_digest(self.token))

    def test_two_stale_challenge_objects_both_count(self):
        """نسختان قديمتان من التحدي لا تكتبان attempts نفسها."""
        first = self._row()
        second = self._row()
        mfa._register_failed_attempt(first)
        mfa._register_failed_attempt(second)
        self.assertEqual(self._row().attempts, 2)

    def test_locked_account_refuses_code_before_checking_it(self):
        for _ in range(5):
            login_security.record_failure(self.user.username, "10.0.0.9", user=self.user)
        with self.assertRaises(mfa.MfaError) as caught:
            mfa.verify_challenge(self.token, code_at(self.device, 1))
        self.assertEqual(caught.exception.status, 429)


class MfaIpThrottleTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="ش")
        self.user = make_user("u-ip", company=self.company)
        enroll(self.user)

    def test_disable_failure_is_recorded_against_client_ip(self):
        with self.assertRaises(mfa.MfaError):
            mfa.disable_mfa(self.user, "wrong-password", "", ip="203.0.113.9")
        ip_key = login_security._keys(self.user.username, "203.0.113.9")[1][1]
        unknown_key = login_security._keys(self.user.username, "")[1][1]
        self.assertTrue(LoginThrottle.objects.filter(scope=LoginThrottle.Scope.IP, key=ip_key).exists())
        self.assertFalse(LoginThrottle.objects.filter(scope=LoginThrottle.Scope.IP, key=unknown_key).exists())


class LoginBeforeMfaTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="ش")
        self.user = make_user("u-mfa-repeat", company=self.company)
        enroll(self.user)
        self.client = APIClient()

    def test_repeated_correct_password_before_mfa_does_not_lock(self):
        for attempt in range(6):
            resp = self.client.post(
                LOGIN,
                {"username": "u-mfa-repeat", "password": PASSWORD},
                format="json",
                REMOTE_ADDR="10.1.1.1",
            )
            self.assertEqual(resp.status_code, 200, f"المحاولة {attempt + 1}: {resp.content!r}")
            self.assertTrue(resp.data.get("mfa_required"))

    def test_enrollment_token_in_query_string_is_ignored(self):
        token = mfa.enrollment_token(self.user)
        resp = self.client.post(f"/api/auth/mfa/setup/?enrollment_token={token}", {}, format="json")
        self.assertEqual(resp.status_code, 401)

    def test_setup_response_is_not_cacheable(self):
        # مستخدم بلا جهاز مؤكَّد: بدء التسجيل لصاحب جهاز قائم يردّ 409 بحق.
        MfaDevice.objects.filter(user=self.user).delete()
        token = mfa.enrollment_token(self.user)
        resp = self.client.post("/api/auth/mfa/setup/", {"enrollment_token": token}, format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("no-store", resp["Cache-Control"])


class SuspiciousSuccessTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="ش")
        self.user = make_user("u-susp", company=self.company)
        self.client = APIClient()

    def test_two_failures_then_success_is_not_flagged(self):
        for _ in range(2):
            self.client.post(LOGIN, {"username": "u-susp", "password": "wrong"}, format="json", REMOTE_ADDR="10.2.2.2")
        resp = self.client.post(
            LOGIN, {"username": "u-susp", "password": PASSWORD}, format="json", REMOTE_ADDR="10.2.2.2"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(AuditLog.objects.filter(details__event="login_success_after_failures").exists())
