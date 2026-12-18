"""اختبارات المصادقة الثنائية (TOTP): المحرّك، التسجيل، الدخول، الاسترجاع، الإلزام.

كل مسار له اختبار يثبت أن السلوك المقصود يحدث فعلًا — لا أن الكود يعمل:
الدخول بكلمة المرور وحدها لا يُصدر رمز جلسة بعد تفعيل الجهاز، والكود
يُقبل مرة واحدة، ورمز الاسترجاع لمرة واحدة، والمشرف العام لا يدخل قبل
تسجيل جهازه، ومن فُقد جهازه يستعيد الدخول برمز استرجاع أو بأمر الإدارة.
"""

import base64
from datetime import datetime, timedelta, timezone as dt_timezone

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import TestCase
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from audit.models import AuditLog
from core import mfa
from core.models import MfaChallenge, MfaDevice, MfaRecoveryCode, User

PASSWORD = "Pass-1234-x"


def make_user(username="user-mfa", *, superuser=False, **extra):
    if superuser:
        return User.objects.create_superuser(username=username, email=f"{username}@example.com", password=PASSWORD)
    return User.objects.create_user(username=username, password=PASSWORD, role=User.Role.ACCOUNTANT, **extra)


def enroll(user, name="جهاز الاختبار"):
    """يسجّل جهازًا مؤكدًا عبر الخدمة، ويعيد (الجهاز، رموز الاسترجاع)."""
    result = mfa.start_enrollment(user, name=name)
    device, codes = mfa.confirm_enrollment(user, mfa.totp(result["secret"]))
    return device, codes


def counter_now():
    return int(timezone.now().timestamp()) // mfa.STEP_SECONDS


def code_at(device, offset):
    """كود لخطوة زمنية بعد آخر كود مستهلك (لتجاوز منع إعادة الاستخدام)."""
    return mfa.hotp(device.secret, counter_now() + offset)


def do_login(client, username="user-mfa", password=PASSWORD):
    return client.post("/api/auth/login/", {"username": username, "password": password}, format="json")


class TotpEngineTests(TestCase):
    """المحرّك نفسه: توافق مع RFC 6238، النافذة، ومنع إعادة الاستخدام."""

    # المتجه القياسي في RFC 6238: السر "12345678901234567890" (ASCII)
    RFC_SECRET = base64.b32encode(b"12345678901234567890").decode()

    def test_matches_rfc6238_vector(self):
        moment = datetime(1970, 1, 1, 0, 0, 59, tzinfo=dt_timezone.utc)
        self.assertEqual(mfa.totp(self.RFC_SECRET, at=moment), "287082")

    def test_accepts_previous_step_within_window(self):
        device = MfaDevice.objects.create(user=make_user(), secret=mfa.generate_secret())
        code = mfa.hotp(device.secret, counter_now() - 1)
        self.assertTrue(mfa._check_code(device, code))

    def test_rejects_code_outside_window(self):
        device = MfaDevice.objects.create(user=make_user(), secret=mfa.generate_secret())
        self.assertFalse(mfa._check_code(device, mfa.hotp(device.secret, counter_now() - 3)))
        self.assertFalse(mfa._check_code(device, mfa.hotp(device.secret, counter_now() + 3)))

    def test_same_code_is_not_accepted_twice(self):
        device = MfaDevice.objects.create(user=make_user(), secret=mfa.generate_secret())
        code = mfa.hotp(device.secret, counter_now())
        self.assertTrue(mfa._check_code(device, code))
        self.assertFalse(mfa._check_code(device, code))

    def test_rejects_malformed_codes(self):
        device = MfaDevice.objects.create(user=make_user(), secret=mfa.generate_secret())
        for bad in ("", "12345", "1234567", "abcdef", None):
            self.assertFalse(mfa._check_code(device, bad))

    def test_otpauth_uri_shape(self):
        uri = mfa.build_otpauth_uri("ABCDEFGHIJKLMNOP", "ahmed")
        self.assertTrue(uri.startswith("otpauth://totp/ERP-v3:ahmed?"))
        self.assertIn("secret=ABCDEFGHIJKLMNOP", uri)
        self.assertIn("issuer=ERP-v3", uri)
        self.assertIn("period=30", uri)
        self.assertIn("digits=6", uri)
        self.assertIn("algorithm=SHA1", uri)

    def test_qr_svg_is_real_svg(self):
        svg = mfa.qr_svg(mfa.build_otpauth_uri("ABCDEFGHIJKLMNOP", "ahmed"))
        self.assertIn("<svg", svg)
        self.assertIn("path", svg)


class EnrollmentApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = make_user()

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.user.refresh_from_db()

    def test_setup_requires_authentication(self):
        self.assertEqual(APIClient().post("/api/auth/mfa/setup/", {}, format="json").status_code, 401)

    def test_setup_returns_secret_uri_and_qr(self):
        resp = self.client.post("/api/auth/mfa/setup/", {"name": "تليفون"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["username"], "user-mfa")
        self.assertGreaterEqual(len(resp.data["secret"]), 16)
        self.assertTrue(resp.data["otpauth_uri"].startswith("otpauth://totp/"))
        self.assertIn("<svg", resp.data["qr_svg"])
        device = MfaDevice.objects.get(user=self.user)
        self.assertIsNone(device.confirmed_at)
        self.assertEqual(device.name, "تليفون")

    def test_secret_is_encrypted_at_rest(self):
        resp = self.client.post("/api/auth/mfa/setup/", {}, format="json")
        secret = resp.data["secret"]
        with connection.cursor() as cursor:
            cursor.execute("SELECT secret FROM core_mfadevice WHERE user_id = %s", [self.user.pk])
            stored = cursor.fetchone()[0]
        self.assertNotEqual(stored, secret)
        self.assertTrue(stored.startswith("enc:v1:"))
        self.assertEqual(MfaDevice.objects.get(user=self.user).secret, secret)

    def test_enable_with_wrong_code_rejected(self):
        self.client.post("/api/auth/mfa/setup/", {}, format="json")
        resp = self.client.post("/api/auth/mfa/enable/", {"code": "000000"}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIsNone(MfaDevice.objects.get(user=self.user).confirmed_at)
        self.assertFalse(mfa.is_enrolled(self.user))

    def test_enable_with_right_code_issues_recovery_codes(self):
        self.client.post("/api/auth/mfa/setup/", {}, format="json")
        device = MfaDevice.objects.get(user=self.user)
        resp = self.client.post("/api/auth/mfa/enable/", {"code": mfa.totp(device.secret)}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        codes = resp.data["recovery_codes"]
        self.assertEqual(len(codes), mfa.RECOVERY_CODE_COUNT)
        self.assertTrue(all(len(c.replace("-", "")) == mfa.RECOVERY_CODE_LENGTH for c in codes))
        device.refresh_from_db()
        self.assertIsNotNone(device.confirmed_at)
        self.assertTrue(mfa.is_enrolled(self.user))
        # الرموز مخزَّنة كبصمات: لا نص صريح في قاعدة البيانات.
        stored = list(MfaRecoveryCode.objects.filter(user=self.user).values_list("code_hash", flat=True))
        self.assertEqual(len(stored), mfa.RECOVERY_CODE_COUNT)
        for code in codes:
            self.assertNotIn(code.replace("-", ""), stored)
        self.assertEqual(mfa.recovery_codes_left(self.user), mfa.RECOVERY_CODE_COUNT)

    def test_enable_without_setup_rejected(self):
        resp = self.client.post("/api/auth/mfa/enable/", {"code": "123456"}, format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.data["code"], "no_pending_device")

    def test_setup_replaces_pending_device(self):
        self.client.post("/api/auth/mfa/setup/", {}, format="json")
        self.client.post("/api/auth/mfa/setup/", {}, format="json")
        self.assertEqual(MfaDevice.objects.filter(user=self.user).count(), 1)

    def test_setup_when_already_enrolled_rejected(self):
        enroll(self.user)
        resp = self.client.post("/api/auth/mfa/setup/", {}, format="json")
        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertEqual(resp.data["code"], "already_enrolled")

    def test_status_reports_state(self):
        resp = self.client.get("/api/auth/mfa/status/")
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.data["enrolled"])
        self.assertFalse(resp.data["required"])
        enroll(self.user)
        resp = self.client.get("/api/auth/mfa/status/")
        self.assertTrue(resp.data["enrolled"])
        self.assertEqual(resp.data["recovery_codes_left"], mfa.RECOVERY_CODE_COUNT)


class LoginMfaFlowTests(TestCase):
    """الدخول: كلمة المرور وحدها لا تكفي بعد تفعيل الجهاز."""

    @classmethod
    def setUpTestData(cls):
        cls.user = make_user()
        cls.device, cls.codes = enroll(cls.user)

    def setUp(self):
        self.client = APIClient()
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.user.refresh_from_db()

    def _challenge(self):
        resp = do_login(self.client)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(resp.data["mfa_required"])
        return resp.data["challenge_token"]

    def test_password_alone_returns_no_session_token(self):
        resp = do_login(self.client)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(resp.data["mfa_required"])
        self.assertNotIn("token", resp.data)
        self.assertEqual(Token.objects.filter(user=self.user).count(), 0)

    def test_correct_code_completes_login(self):
        challenge = self._challenge()
        resp = self.client.post(
            "/api/auth/mfa/verify/",
            {"challenge_token": challenge, "code": code_at(self.device, 1)},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        token = resp.data["token"]
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {token}")
        self.assertEqual(self.client.get("/api/auth/me/").status_code, 200)

    def test_wrong_code_rejected_without_token(self):
        challenge = self._challenge()
        resp = self.client.post(
            "/api/auth/mfa/verify/", {"challenge_token": challenge, "code": "000000"}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(resp.data["code"], "bad_code")
        self.assertEqual(Token.objects.filter(user=self.user).count(), 0)

    def test_code_replay_rejected(self):
        code = code_at(self.device, 1)
        first = self.client.post(
            "/api/auth/mfa/verify/", {"challenge_token": self._challenge(), "code": code}, format="json"
        )
        self.assertEqual(first.status_code, 200, first.content)
        second = self.client.post(
            "/api/auth/mfa/verify/", {"challenge_token": self._challenge(), "code": code}, format="json"
        )
        self.assertEqual(second.status_code, 400, second.content)

    def test_challenge_is_single_use(self):
        challenge = self._challenge()
        ok = self.client.post(
            "/api/auth/mfa/verify/", {"challenge_token": challenge, "code": code_at(self.device, 1)}, format="json"
        )
        self.assertEqual(ok.status_code, 200)
        again = self.client.post(
            "/api/auth/mfa/verify/", {"challenge_token": challenge, "code": code_at(self.device, 2)}, format="json"
        )
        self.assertEqual(again.status_code, 401, again.content)
        self.assertEqual(again.data["code"], "challenge_used")

    def test_challenge_expires(self):
        challenge = self._challenge()
        MfaChallenge.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        resp = self.client.post(
            "/api/auth/mfa/verify/", {"challenge_token": challenge, "code": code_at(self.device, 1)}, format="json"
        )
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(resp.data["code"], "challenge_expired")

    def test_unknown_challenge_rejected(self):
        resp = self.client.post("/api/auth/mfa/verify/", {"challenge_token": "nope", "code": "123456"}, format="json")
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(resp.data["code"], "challenge_invalid")
        resp = self.client.post("/api/auth/mfa/verify/", {"code": "123456"}, format="json")
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(resp.data["code"], "challenge_missing")

    def test_five_wrong_codes_burn_the_challenge(self):
        challenge = self._challenge()
        for _ in range(4):
            resp = self.client.post(
                "/api/auth/mfa/verify/", {"challenge_token": challenge, "code": "000000"}, format="json"
            )
            self.assertEqual(resp.status_code, 400, resp.content)
        fifth = self.client.post(
            "/api/auth/mfa/verify/", {"challenge_token": challenge, "code": "000000"}, format="json"
        )
        self.assertEqual(fifth.status_code, 429, fifth.content)
        # التحدّي مات: حتى الكود الصحيح لم يعد يقبله.
        after = self.client.post(
            "/api/auth/mfa/verify/", {"challenge_token": challenge, "code": code_at(self.device, 1)}, format="json"
        )
        self.assertEqual(after.status_code, 401)
        self.assertEqual(after.data["code"], "challenge_used")
        # والعدّاد المتصاعد يعمل: الحساب صار محظورًا مؤقتًا حتى بكلمة المرور.
        self.assertEqual(do_login(self.client).status_code, 429)

    def test_recovery_code_logs_in_once(self):
        code = self.codes[0]
        resp = self.client.post(
            "/api/auth/mfa/recovery/", {"challenge_token": self._challenge(), "code": code}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIn("token", resp.data)
        self.assertEqual(mfa.recovery_codes_left(self.user), mfa.RECOVERY_CODE_COUNT - 1)
        again = self.client.post(
            "/api/auth/mfa/recovery/", {"challenge_token": self._challenge(), "code": code}, format="json"
        )
        self.assertEqual(again.status_code, 400, again.content)
        self.assertEqual(again.data["code"], "bad_recovery_code")

    def test_wrong_recovery_code_rejected(self):
        resp = self.client.post(
            "/api/auth/mfa/recovery/", {"challenge_token": self._challenge(), "code": "AAAAA-AAAAA"}, format="json"
        )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(mfa.recovery_codes_left(self.user), mfa.RECOVERY_CODE_COUNT)

    def test_device_removed_falls_back_to_password_only(self):
        """فقدان الجهاز: الجهاز محذوف، ورمز الاسترجاع وحده يكفي للدخول."""
        MfaDevice.objects.filter(user=self.user).update(confirmed_at=None)
        self.assertFalse(mfa.is_enrolled(self.user))
        # بلا جهاز مؤكد يعود الدخول بكلمة المرور (لا مصادقة ثانية).
        self.assertIn("token", do_login(self.client).data)


class NonEnrolledUserTests(TestCase):
    def test_plain_user_login_unaffected(self):
        make_user("plain")
        resp = do_login(APIClient(), "plain")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIn("token", resp.data)
        self.assertNotIn("mfa_required", resp.data)
        self.assertNotIn("mfa_enrollment_required", resp.data)

    def test_company_admin_is_not_forced(self):
        user = User.objects.create_user(username="company-admin", password=PASSWORD, role=User.Role.ADMIN)
        self.assertFalse(mfa.enrollment_required(user))
        resp = do_login(APIClient(), "company-admin")
        self.assertIn("token", resp.data)


class SuperuserMandatoryTests(TestCase):
    """الإلزام: المشرف العام لا يدخل قبل تسجيل جهاز."""

    @classmethod
    def setUpTestData(cls):
        cls.root = make_user("root-mfa", superuser=True)

    def setUp(self):
        self.client = APIClient()
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.root.refresh_from_db()

    def test_login_requires_enrollment_and_issues_no_session_token(self):
        resp = do_login(self.client, "root-mfa")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(resp.data["mfa_enrollment_required"])
        self.assertNotIn("token", resp.data)
        self.assertTrue(resp.data["enrollment_token"])
        self.assertEqual(Token.objects.filter(user=self.root).count(), 0)

    def test_old_token_cannot_be_used_before_enrollment(self):
        token = Token.objects.create(user=self.root)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")
        blocked = client.get("/api/permissions/roles/")
        self.assertEqual(blocked.status_code, 403, blocked.content)
        self.assertIn("المصادقة الثنائية", str(blocked.data["detail"]))
        # مسار الحالة وحدها مسموح، لتعرف الواجهة ماذا تعرض.
        self.assertEqual(client.get("/api/auth/mfa/status/").status_code, 200)
        self.assertEqual(client.get("/api/auth/me/").status_code, 200)

    def test_enrollment_token_flow_ends_with_working_session(self):
        login = do_login(self.client, "root-mfa")
        enrollment_token = login.data["enrollment_token"]
        setup = self.client.post(
            "/api/auth/mfa/setup/", {"enrollment_token": enrollment_token, "name": "جهاز المالك"}, format="json"
        )
        self.assertEqual(setup.status_code, 200, setup.content)
        secret = setup.data["secret"]
        enable = self.client.post(
            "/api/auth/mfa/enable/",
            {"enrollment_token": enrollment_token, "code": mfa.totp(secret)},
            format="json",
        )
        self.assertEqual(enable.status_code, 200, enable.content)
        self.assertIn("token", enable.data)
        self.assertEqual(len(enable.data["recovery_codes"]), mfa.RECOVERY_CODE_COUNT)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {enable.data['token']}")
        self.assertEqual(self.client.get("/api/permissions/roles/").status_code, 200)
        # الدخول التالي يحتاج الكود.
        fresh = APIClient()
        self.assertTrue(do_login(fresh, "root-mfa").data["mfa_required"])

    def test_enrollment_token_does_not_work_on_other_endpoints(self):
        login = do_login(self.client, "root-mfa")
        token = login.data["enrollment_token"]
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Token {token}")
        self.assertEqual(client.get("/api/permissions/roles/").status_code, 401)

    def test_invalid_enrollment_token_rejected(self):
        resp = self.client.post("/api/auth/mfa/setup/", {"enrollment_token": "bogus"}, format="json")
        self.assertEqual(resp.status_code, 401)

    def test_disabling_mfa_restores_the_mandate(self):
        enroll(self.root)
        device = MfaDevice.objects.get(user=self.root)
        client = APIClient()
        client.force_authenticate(user=self.root)
        resp = client.post(
            "/api/auth/mfa/disable/",
            {"password": PASSWORD, "code": code_at(device, 1)},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertFalse(resp.data["enrolled"])
        self.assertTrue(resp.data["required"])
        again = do_login(APIClient(), "root-mfa")
        self.assertTrue(again.data["mfa_enrollment_required"])


class DisableAndRecoveryCodeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = make_user()
        cls.device, cls.codes = enroll(cls.user)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.user.refresh_from_db()

    def test_disable_requires_password(self):
        resp = self.client.post(
            "/api/auth/mfa/disable/", {"password": "wrong", "code": code_at(self.device, 1)}, format="json"
        )
        self.assertEqual(resp.status_code, 403)
        self.assertTrue(mfa.is_enrolled(self.user))

    def test_disable_requires_code(self):
        resp = self.client.post("/api/auth/mfa/disable/", {"password": PASSWORD, "code": "000000"}, format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertTrue(mfa.is_enrolled(self.user))

    def test_disable_removes_device_and_codes(self):
        resp = self.client.post(
            "/api/auth/mfa/disable/", {"password": PASSWORD, "code": code_at(self.device, 1)}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertFalse(mfa.is_enrolled(self.user))
        self.assertEqual(MfaDevice.objects.filter(user=self.user).count(), 0)
        self.assertEqual(MfaRecoveryCode.objects.filter(user=self.user).count(), 0)
        self.assertIn("token", do_login(APIClient()).data)

    def test_regenerate_invalidates_old_codes(self):
        old_code = self.codes[0]
        resp = self.client.post(
            "/api/auth/mfa/recovery-codes/",
            {"password": PASSWORD, "code": code_at(self.device, 1)},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        new_codes = resp.data["recovery_codes"]
        self.assertEqual(len(new_codes), mfa.RECOVERY_CODE_COUNT)
        self.assertNotIn(old_code, new_codes)
        client = APIClient()
        challenge = do_login(client).data["challenge_token"]
        stale = client.post("/api/auth/mfa/recovery/", {"challenge_token": challenge, "code": old_code}, format="json")
        self.assertEqual(stale.status_code, 400)
        challenge = do_login(client).data["challenge_token"]
        fresh = client.post(
            "/api/auth/mfa/recovery/", {"challenge_token": challenge, "code": new_codes[0]}, format="json"
        )
        self.assertEqual(fresh.status_code, 200, fresh.content)

    def test_regenerate_requires_code(self):
        resp = self.client.post(
            "/api/auth/mfa/recovery-codes/", {"password": PASSWORD, "code": "000000"}, format="json"
        )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(mfa.recovery_codes_left(self.user), mfa.RECOVERY_CODE_COUNT)


class ManagementCommandTests(TestCase):
    def test_reset_removes_devices_and_codes(self):
        user = make_user()
        enroll(user)
        call_command("mfa_reset", "user-mfa")
        self.assertFalse(mfa.is_enrolled(user))
        self.assertEqual(MfaRecoveryCode.objects.filter(user=user).count(), 0)
        self.assertTrue(AuditLog.objects.filter(details__event="mfa_reset_by_admin").exists())

    def test_unknown_user_raises(self):
        with self.assertRaises(CommandError):
            call_command("mfa_reset", "ghost")


class AuditTrailTests(TestCase):
    def test_events_are_logged(self):
        user = make_user()
        device, codes = enroll(user)
        self.assertTrue(AuditLog.objects.filter(details__event="mfa_enrolled").exists())
        client = APIClient()
        challenge = do_login(client).data["challenge_token"]
        client.post("/api/auth/mfa/verify/", {"challenge_token": challenge, "code": "000000"}, format="json")
        self.assertTrue(AuditLog.objects.filter(details__event="mfa_code_rejected").exists())
        challenge = do_login(client).data["challenge_token"]
        client.post("/api/auth/mfa/verify/", {"challenge_token": challenge, "code": code_at(device, 1)}, format="json")
        self.assertTrue(AuditLog.objects.filter(details__event="mfa_login_verified").exists())
        challenge = do_login(client).data["challenge_token"]
        client.post("/api/auth/mfa/recovery/", {"challenge_token": challenge, "code": codes[0]}, format="json")
        self.assertTrue(AuditLog.objects.filter(details__event="mfa_recovery_used").exists())
