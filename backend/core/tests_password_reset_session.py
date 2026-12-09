"""اختبارات مسار إعادة تعيين كلمة المرور بعد التصلية.

- الرمز لا يعيش في عنوان الصفحة: يُرسل في fragment، ويُصرف بجلسة استعادة
  قصيرة محفوظة على السيرفر (هي المرجع)، والرمز لا يظهر في أي استجابة.
- الرمز القديم لا يُلغى إلا بعد نجاح إرسال الجديد: فشل الإرسال لا يترك
  المستخدم بلا رابط شغّال.
"""

import hashlib
import re
from datetime import timedelta
from unittest import mock

from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from core.models import PasswordResetSession, PasswordResetToken, User
from retail.tests import make_company

LINK_TOKEN_RE = re.compile(r"#token=(\S+)")


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class PasswordResetSessionTests(TestCase):
    def setUp(self):
        cache.clear()
        self.company, self.branch, self.user = make_company()
        self.user.email = "user@example.com"
        self.user.save(update_fields=["email"])
        self.client = APIClient()

    def tearDown(self):
        cache.clear()

    def _forgot(self, identifier="user@example.com"):
        return self.client.post("/api/auth/forgot-password/", {"identifier": identifier}, format="json")

    def _exchange(self, token):
        return self.client.post("/api/auth/reset-session/", {"token": token}, format="json")

    def _reset(self, payload):
        return self.client.post("/api/auth/reset-password/", payload, format="json")

    def _token_from_last_mail(self) -> str:
        match = LINK_TOKEN_RE.search(mail.outbox[-1].body)
        self.assertIsNotNone(match, "رسالة الاستعادة لا تحمل رابطًا بالرمز")
        return match.group(1)

    # 1) الرابط يحمل الرمز في fragment لا في query
    def test_reset_link_uses_fragment_not_query(self):
        resp = self._forgot()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(mail.outbox), 1)
        body = mail.outbox[0].body
        self.assertIn("/reset-password#token=", body)
        self.assertNotIn("?token=", body)
        token = self._token_from_last_mail()
        self.assertNotIn(token, resp.content.decode())

    # 2) الصرف يعيد جلسة قصيرة ولا يعيد الرمز، بترويسات خصوصية
    def test_exchange_returns_session_without_echoing_token(self):
        self._forgot()
        token = self._token_from_last_mail()
        resp = self._exchange(token)
        self.assertEqual(resp.status_code, 200, resp.content)
        raw_session = resp.data["reset_session"]
        self.assertTrue(raw_session)
        self.assertNotIn(token, resp.content.decode())
        self.assertNotIn(raw_session, str(PasswordResetSession.objects.values_list("session_hash", flat=True)))
        self.assertIn("no-store", resp["Cache-Control"])
        self.assertEqual(resp["Referrer-Policy"], "no-referrer")
        self.assertNotIn("Location", resp.headers)
        self.assertLessEqual(resp.data["expires_in"], 15 * 60)

    # 3) الرمز أحادي الاستخدام عند الصرف
    def test_token_single_use(self):
        self._forgot()
        token = self._token_from_last_mail()
        self.assertEqual(self._exchange(token).status_code, 200)
        self.assertEqual(self._exchange(token).status_code, 400)

    # 4) الجلسة تعيّن كلمة المرور، تُبطل جلسات الدخول، ولا تعمل مرتين
    def test_session_resets_password_once_and_revokes_tokens(self):
        old_token = Token.objects.create(user=self.user)
        self._forgot()
        raw_session = self._exchange(self._token_from_last_mail()).data["reset_session"]
        resp = self._reset(
            {"reset_session": raw_session, "new_password": "newpass123", "confirm_password": "newpass123"}
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("newpass123"))
        self.assertFalse(Token.objects.filter(key=old_token.key).exists())
        self.assertFalse(PasswordResetSession.objects.filter(used_at__isnull=True).exists())
        self.assertFalse(PasswordResetToken.objects.filter(used_at__isnull=True).exists())
        again = self._reset({"reset_session": raw_session, "new_password": "another123"})
        self.assertEqual(again.status_code, 400)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("newpass123"))

    # 5) الجلسة المنتهية تُرفض
    def test_expired_session_refused(self):
        raw = "session-value-for-test"
        PasswordResetSession.objects.create(
            user=self.user,
            session_hash=hashlib.sha256(raw.encode()).hexdigest(),
            expires_at=timezone.now() - timedelta(minutes=1),
        )
        resp = self._reset({"reset_session": raw, "new_password": "newpass123"})
        self.assertEqual(resp.status_code, 400, resp.content)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("pass1234"))

    # 6) مسار الرمز المباشر ما زال يعمل (توافق مع روابط قديمة/عملاء قدامى)
    def test_legacy_token_path_still_works(self):
        self._forgot()
        token = self._token_from_last_mail()
        resp = self._reset({"token": token, "new_password": "legacypass1", "confirm_password": "legacypass1"})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("legacypass1"))

    # 7) فشل إرسال الرابط الجديد لا يلغي القديم
    def test_old_token_survives_failed_send(self):
        self._forgot()
        first_token = self._token_from_last_mail()
        before = PasswordResetToken.objects.filter(user=self.user, used_at__isnull=True).count()
        with mock.patch("notifications.services.send_notification_email", return_value=False):
            resp = self._forgot()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            PasswordResetToken.objects.filter(user=self.user, used_at__isnull=True).count(), before
        )
        # القديم ما زال صالحًا
        self.assertEqual(self._exchange(first_token).status_code, 200)

    # 8) بعد نجاح الإرسال الجديد يُلغى القديم
    def test_new_token_supersedes_old_after_successful_send(self):
        self._forgot()
        first_token = self._token_from_last_mail()
        self._forgot()
        second_token = self._token_from_last_mail()
        self.assertNotEqual(first_token, second_token)
        self.assertEqual(self._exchange(first_token).status_code, 400)
        self.assertEqual(self._exchange(second_token).status_code, 200)

    # 9) لا رمز في أي استجابة ولا في أي إعادة توجيه
    def test_token_never_appears_in_responses(self):
        forgot = self._forgot()
        token = self._token_from_last_mail()
        exchange = self._exchange(token)
        raw_session = exchange.data["reset_session"]
        reset = self._reset(
            {"reset_session": raw_session, "new_password": "newpass123", "confirm_password": "newpass123"}
        )
        for resp in (forgot, exchange, reset):
            self.assertNotIn(token, resp.content.decode())
            self.assertNotIn("Location", resp.headers)

    # 10) بريد غير مؤكد لا يستقبل رابط استعادة
    def test_unverified_email_gets_no_reset_link(self):
        self.user.email_verified = False
        self.user.save(update_fields=["email_verified"])
        resp = self._forgot()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(mail.outbox, [])
        self.assertTrue(PasswordResetToken.objects.filter(user=self.user).count() == 0)
