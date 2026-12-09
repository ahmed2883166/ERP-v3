"""اختبارات تغيير بريد المستخدم: لا اعتماد قبل التحقق.

السيناريو المحمي: من يملك جلسة (أو مدير أخطأ في الكتابة) يحوّل بريد حساب
إلى عنوان يملكه، ثم يطلب رابط استعادة كلمة المرور فيصل إليه ويستولي على
الحساب. القاعدة: البريد الجديد لا يصبح فعّالًا قبل فتح رابط التحقق،
والقديم يظل هو الذي تصله روابط الاستعادة.
"""

import re
from unittest import mock

from django.core import mail
from django.core import signing
from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from audit.models import AuditLog
from core.email_change import EMAIL_CHANGE_SALT
from core.models import User
from retail.tests import make_company

TOKEN_RE = re.compile(r"#token=(\S+)")


def token_from_mail(message) -> str:
    match = TOKEN_RE.search(message.body)
    assert match is not None, "رسالة التأكيد لا تحمل رابط توكن"
    return match.group(1)


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class EmailChangeTests(TestCase):
    def setUp(self):
        cache.clear()
        self.company, self.branch, self.user = make_company()
        self.user.email = "old@example.com"
        self.user.save(update_fields=["email"])
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def tearDown(self):
        cache.clear()

    def _request_change(self, new_email="new@example.com", password="pass1234"):
        return self.client.post(
            "/api/auth/change-email/",
            {"email": new_email, "current_password": password},
            format="json",
        )

    def _confirm(self, token):
        return APIClient().post("/api/auth/confirm-email-change/", {"token": token}, format="json")

    def _forgot(self, identifier):
        return APIClient().post("/api/auth/forgot-password/", {"identifier": identifier}, format="json")

    # 1) التغيير لا يمسّ البريد الفعّال، والتوكن لا يظهر في الاستجابة
    def test_change_keeps_old_email_effective_and_hides_token(self):
        resp = self._request_change()
        self.assertEqual(resp.status_code, 200, resp.content)
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "old@example.com")
        self.assertEqual(self.user.pending_email, "new@example.com")
        self.assertTrue(self.user.email_verified)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["new@example.com"])
        token = token_from_mail(mail.outbox[0])
        self.assertNotIn(token, resp.content.decode())
        self.assertIn("/confirm-email#token=", mail.outbox[0].body)

    # 2) رابط الاستعادة يذهب للبريد المؤكد (القديم) قبل أي تغيير
    def test_reset_link_goes_to_confirmed_address(self):
        resp = self._forgot("old@example.com")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["old@example.com"])

    # 3) وجود بريد معلّق يمنع إرسال أي رابط استعادة (لا للقديم ولا للجديد)
    def test_pending_email_blocks_password_reset(self):
        self._request_change()
        mail.outbox.clear()
        resp = self._forgot("old@example.com")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(mail.outbox, [])
        event = AuditLog.objects.filter(details__event="password_reset_refused").first()
        self.assertIsNotNone(event)
        self.assertEqual(event.details["reason"], "pending_email_change")

    # 4) التأكيد يعتمد الجديد ويصبح هو المستقبل لروابط الاستعادة
    def test_confirmation_promotes_new_email(self):
        self._request_change()
        token = token_from_mail(mail.outbox[0])
        resp = self._confirm(token)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "new@example.com")
        self.assertEqual(self.user.pending_email, "")
        self.assertTrue(self.user.email_verified)
        self.assertEqual(self.user.pending_email_token_hash, "")
        mail.outbox.clear()
        self._forgot("new@example.com")
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["new@example.com"])

    # 5) التوكن يعمل مرة واحدة فقط
    def test_confirmation_token_is_single_use(self):
        self._request_change()
        token = token_from_mail(mail.outbox[0])
        self.assertEqual(self._confirm(token).status_code, 200)
        second = self._confirm(token)
        self.assertEqual(second.status_code, 400, second.content)
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "new@example.com")

    # 6) توكن صادر لبريد سابق يبطل بعد طلب تغيير جديد
    def test_stale_token_rejected_after_new_request(self):
        self._request_change("first@example.com")
        first_token = token_from_mail(mail.outbox[0])
        mail.outbox.clear()
        self._request_change("second@example.com")
        resp = self._confirm(first_token)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "old@example.com")
        self.assertEqual(self.user.pending_email, "second@example.com")
        self.assertTrue(
            AuditLog.objects.filter(details__event="email_change_rejected").exists()
        )

    # 7) توكن موقّع صحيح لكنه يحمل بريدًا آخر يُرفض
    def test_token_bound_to_another_address_rejected(self):
        self._request_change("right@example.com")
        forged = signing.dumps(
            {"uid": self.user.pk, "email": "other@example.com", "nonce": "abc"},
            salt=EMAIL_CHANGE_SALT,
        )
        resp = self._confirm(forged)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "old@example.com")

    # 8) التوكن المنتهي يُرفض
    def test_expired_token_rejected(self):
        self._request_change()
        token = token_from_mail(mail.outbox[0])
        with mock.patch("core.email_change.token_max_age", return_value=0):
            resp = self._confirm(token)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "old@example.com")

    # 9) الطلب يتطلب كلمة المرور الحالية
    def test_change_requires_current_password(self):
        resp = self._request_change(password="wrong-password")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(mail.outbox, [])
        self.user.refresh_from_db()
        self.assertEqual(self.user.pending_email, "")

    # 10) بريد مستخدم في حساب آخر يُرفض (فعّالًا أو معلّقًا)
    def test_email_taken_rejected(self):
        User.objects.create_user(username="other", password="pass1234", email="taken@example.com")
        resp = self._request_change("taken@example.com")
        self.assertEqual(resp.status_code, 400, resp.content)
        pending_other = User.objects.create_user(username="third", password="pass1234")
        pending_other.pending_email = "reserved@example.com"
        pending_other.save(update_fields=["pending_email"])
        resp = self._request_change("reserved@example.com")
        self.assertEqual(resp.status_code, 400, resp.content)

    # 11) تعديل المدير للبريد يمر بنفس المسار ويُسجَّل
    def test_admin_update_goes_pending_and_is_audited(self):
        target = User.objects.create_user(
            username="emp", password="pass1234", email="emp@example.com", company=self.company, branch=self.branch
        )
        resp = self.client.patch(f"/api/core/users/{target.pk}/", {"email": "mgr@example.com"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        target.refresh_from_db()
        self.assertEqual(target.email, "emp@example.com")
        self.assertEqual(target.pending_email, "mgr@example.com")
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["mgr@example.com"])
        event = AuditLog.objects.filter(details__event="email_change_requested").first()
        self.assertIsNotNone(event)
        self.assertEqual(event.details["from"], "emp@example.com")
        self.assertEqual(event.details["to"], "mgr@example.com")
        self.assertEqual(event.details["actor_username"], self.user.username)

    # 12) إلغاء المدير للتغيير المعلّق يعيد الحالة كما كانت ويُسجَّل
    def test_admin_cancel_pending_change(self):
        target = User.objects.create_user(
            username="emp", password="pass1234", email="emp@example.com", company=self.company, branch=self.branch
        )
        self.client.patch(f"/api/core/users/{target.pk}/", {"email": "mgr@example.com"}, format="json")
        resp = self.client.post(f"/api/core/users/{target.pk}/cancel-email-change/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        target.refresh_from_db()
        self.assertEqual(target.pending_email, "")
        self.assertEqual(target.email, "emp@example.com")
        event = AuditLog.objects.filter(details__event="email_change_cancelled").first()
        self.assertIsNotNone(event)
        self.assertEqual(event.details["cancelled_email"], "mgr@example.com")
        # الإلغاء مرتين: الثانية 400 (لا شيء معلّق)
        again = self.client.post(f"/api/core/users/{target.pk}/cancel-email-change/", {}, format="json")
        self.assertEqual(again.status_code, 400)

    # 13) إنشاء حساب ببريد (مسار الأدمن) لا يحتاج تحققًا — لا تعطيل للتسجيل
    def test_created_user_email_counts_as_verified(self):
        resp = self.client.post(
            "/api/core/users/",
            {
                "username": "fresh",
                "password": "pass1234",
                "email": "fresh@example.com",
                "role": "viewer",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        created = User.objects.get(username="fresh")
        self.assertEqual(created.email, "fresh@example.com")
        self.assertTrue(created.email_verified)
        self.assertEqual(created.pending_email, "")
