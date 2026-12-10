"""CSP في وضع Report-Only: ترويسة موجودة على كل رد، ولا حجب.

القرار (2026-12-10): نُرسل السياسة Report-Only أسبوعًا لجمع المخالفات قبل
تحويلها إلى Content-Security-Policy المُلزم. الاختبار يثبّت أن الترويسة
غير المُلزمة تُرسل، وأن الترويسة المُلزمة لا تُرسل بعد.
"""

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core.privacy_headers import CSP_REPORT_ONLY_POLICY


class CspReportOnlyTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def test_report_only_header_present(self):
        resp = self.client.get("/api/activities/")
        self.assertEqual(resp["Content-Security-Policy-Report-Only"], CSP_REPORT_ONLY_POLICY)
        self.assertNotIn("Content-Security-Policy", resp)

    def test_policy_blocks_framing_and_plugins(self):
        self.assertIn("frame-ancestors 'none'", CSP_REPORT_ONLY_POLICY)
        self.assertIn("object-src 'none'", CSP_REPORT_ONLY_POLICY)
        self.assertIn("script-src 'self'", CSP_REPORT_ONLY_POLICY)

    @override_settings(CSP_REPORT_ONLY_ENABLED=False)
    def test_header_can_be_switched_off(self):
        resp = self.client.get("/api/activities/")
        self.assertNotIn("Content-Security-Policy-Report-Only", resp)
