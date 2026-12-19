# -*- coding: utf-8 -*-
"""وضع القراءة فقط عند انتهاء الترخيص — قرار أحمد (١٧ ديسمبر ٢٠٢٦).

بيانات العميل لا تُحبس مقابل فلوس: الترخيص المنتهي أو المفقود يمنع الكتابة
وحدها، ويترك العرض والتقارير والنسخ الاحتياطي والاسترجاع والتصدير تعمل.
الترخيص التالف أو لجهاز آخر يبقى رفضًا كاملًا.
"""

from unittest.mock import patch

from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase

from core import license_gate


def _status(reason, ok=False):
    return license_gate._status(ok, reason, "رسالة", None)


class ReadOnlyPolicyTests(SimpleTestCase):
    def test_expired_and_missing_are_read_only(self):
        self.assertTrue(_status("expired")["read_only"])
        self.assertTrue(_status("missing")["read_only"])

    def test_tampered_or_other_machine_is_not_read_only(self):
        for reason in ("invalid", "machine", "unreadable", "error"):
            with self.subTest(reason=reason):
                self.assertFalse(_status(reason)["read_only"], reason)

    def test_reads_pass_and_writes_do_not(self):
        self.assertTrue(license_gate.read_only_allows("GET", "/api/inventory/products/"))
        self.assertTrue(license_gate.read_only_allows("HEAD", "/api/reports/x/"))
        self.assertFalse(license_gate.read_only_allows("POST", "/api/inventory/products/"))
        self.assertFalse(license_gate.read_only_allows("DELETE", "/api/inventory/products/1/"))
        self.assertFalse(license_gate.read_only_allows("PATCH", "/api/inventory/products/1/"))

    def test_backup_restore_export_setup_and_auth_always_pass(self):
        for method, path in (
            ("POST", "/api/backup/restore/"),
            ("POST", "/api/backup/company-backups/upload-restore/"),
            ("POST", "/api/backup/download/"),
            ("POST", "/api/setup/"),
            ("POST", "/api/auth/login/"),
        ):
            with self.subTest(path=path):
                self.assertTrue(license_gate.read_only_allows(method, path))


class MiddlewareTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.reached = HttpResponse("ok")

    def _call(self, method, path, status):
        middleware = license_gate.LicenseGateMiddleware(lambda request: self.reached)
        request = getattr(self.factory, method.lower())(path)
        with (
            patch.object(license_gate, "skip_reason", return_value=False),
            patch.object(license_gate, "license_status", return_value=status),
        ):
            return middleware(request)

    def test_expired_licence_still_serves_reads(self):
        response = self._call("get", "/api/inventory/products/", _status("expired"))
        self.assertEqual(response.status_code, 200)

    def test_expired_licence_blocks_writes_with_a_clear_code(self):
        response = self._call("post", "/api/inventory/products/", _status("expired"))
        self.assertEqual(response.status_code, 403)
        self.assertIn("license_read_only", response.content.decode("utf-8"))

    def test_expired_licence_still_allows_backup_restore(self):
        response = self._call("post", "/api/backup/restore/", _status("expired"))
        self.assertEqual(response.status_code, 200)

    def test_missing_licence_is_read_only_too(self):
        self.assertEqual(self._call("get", "/api/reports/x/", _status("missing")).status_code, 200)
        self.assertEqual(self._call("post", "/api/reports/x/", _status("missing")).status_code, 403)

    def test_tampered_licence_is_still_rejected_entirely(self):
        response = self._call("get", "/api/inventory/products/", _status("invalid"))
        self.assertEqual(response.status_code, 503)
        self.assertIn("license_invalid", response.content.decode("utf-8"))

    def test_valid_licence_passes_everything(self):
        response = self._call("post", "/api/inventory/products/", _status("ok", ok=True))
        self.assertEqual(response.status_code, 200)
