"""بنود مراجعة ٢٢ ديسمبر: حد معدل على مسارات الرموز، ورسالة تغيير البريد."""

from __future__ import annotations

import inspect
from unittest import mock

from django.test import TestCase
from rest_framework.test import APIClient

from core import email_change_views, password_reset


class ResetPathRateLimitTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def test_reset_password_is_rate_limited(self):
        with mock.patch.object(password_reset, "RESET_PASSWORD_LIMIT_PER_HOUR", 1):
            first = self.client.post("/api/auth/reset-password/", {}, format="json", REMOTE_ADDR="198.51.100.7")
            second = self.client.post("/api/auth/reset-password/", {}, format="json", REMOTE_ADDR="198.51.100.7")
        self.assertEqual(first.status_code, 400)
        self.assertEqual(second.status_code, 429)

    def test_reset_session_exchange_is_rate_limited(self):
        with mock.patch.object(password_reset, "RESET_EXCHANGE_LIMIT_PER_HOUR", 1):
            first = self.client.post(
                "/api/auth/reset-session/", {"token": "x"}, format="json", REMOTE_ADDR="198.51.100.8"
            )
            second = self.client.post(
                "/api/auth/reset-session/", {"token": "x"}, format="json", REMOTE_ADDR="198.51.100.8"
            )
        self.assertEqual(first.status_code, 400)
        self.assertEqual(second.status_code, 429)


class ConfirmEmailRateLimitTests(TestCase):
    def test_confirm_email_change_is_rate_limited(self):
        client = APIClient()
        with mock.patch.object(email_change_views, "MAX_CONFIRM_ATTEMPTS_PER_HOUR", 1):
            first = client.post(
                "/api/auth/confirm-email-change/", {"token": "x"}, format="json", REMOTE_ADDR="198.51.100.9"
            )
            second = client.post(
                "/api/auth/confirm-email-change/", {"token": "x"}, format="json", REMOTE_ADDR="198.51.100.9"
            )
        self.assertEqual(first.status_code, 400)
        self.assertEqual(second.status_code, 429)


class EmailChangeMessageTests(TestCase):
    def test_message_says_reset_links_are_suspended(self):
        # change_email ملفوف بـ@api_view، فـgetsource عليه يرجع غلاف DRF لا نص الرسالة.
        source = inspect.getsource(email_change_views)
        self.assertIn("موقوفة بالبريد", source)
        self.assertNotIn("وتصله رسائل إعادة تعيين كلمة المرور", source)
