"""اختبارات بوابة الترخيص داخل التطبيق (core/license_gate.py).

الاختبارات تعمل بـDEBUG=false وTESTING=false وsys.argv بلا `test` — أي في
نفس ظرف الخادم الحقيقي — وإلا كانت البوابة تتخطى نفسها فلا يُختبر شيء.
المفاتيح تُولَّد داخل الاختبار، فلا يعتمد أي اختبار على المفتاح الحقيقي.
"""

import base64
import json
import os
import tempfile
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from django.test import SimpleTestCase, override_settings

from core import license_gate

SERVER_ARGV = ["manage.py", "runserver", "127.0.0.1:8000"]
# مسار API غير موجود: 404 تعني أن البوابة سمحت بالطلب، و503 تعني أنها ردّته.
PROBE_API = "/api/__license_gate_probe__/"
PROBE_PAGE = "/dashboard/"


def _keypair():
    private = ec.generate_private_key(ec.SECP256R1())
    public_pem = (
        private.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode("utf-8")
    )
    return private, public_pem


def _claims(**overrides):
    claims = {
        "customer": "شركة النقل الثقيل",
        "edition": "client",
        "issued": "2026-12-13",
        "expires": (date.today() + timedelta(days=30)).isoformat(),
        "machine": "",
    }
    claims.update(overrides)
    return claims


def _document(private, claims, *, payload_override=None):
    payload = json.dumps(claims, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    signature = base64.b64encode(private.sign(payload.encode("utf-8"), ec.ECDSA(hashes.SHA256()))).decode("ascii")
    if payload_override is not None:
        payload = payload_override
    return json.dumps({"payload": payload, "signature": signature}, ensure_ascii=False).encode("utf-8")


class LicenseGateTests(SimpleTestCase):
    """البوابة في ظرف الخادم: ترفض الترخيص غير السليم وتسمح بالسليم."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.license_path = Path(self.tmp.name) / "license.json"
        self.private, self.public_pem = _keypair()
        patcher = mock.patch.object(license_gate.license_key, "PUBLIC_KEY_PEM", self.public_pem)
        patcher.start()
        self.addCleanup(patcher.stop)
        argv = mock.patch("sys.argv", SERVER_ARGV)
        argv.start()
        self.addCleanup(argv.stop)
        license_gate.reset_cache()
        self.addCleanup(license_gate.reset_cache)

    def _settings(self, **overrides):
        base = {
            "DEBUG": False,
            "TESTING": False,
            "LICENSE_ENFORCEMENT": True,
            "LICENSE_FILE": str(self.license_path),
            "LICENSE_CACHE_SECONDS": 60,
        }
        base.update(overrides)
        return override_settings(**base)

    def _write(self, raw: bytes):
        self.license_path.write_bytes(raw)

    def _get(self, path=PROBE_API, **headers):
        with self._settings():
            return self.client.get(path, **headers)

    # ————— ترخيص سليم يعدي —————

    def test_valid_license_passes(self):
        self._write(_document(self.private, _claims()))
        self.assertEqual(self._get().status_code, 404)

    # ————— الترخيص المعدّل يترفض —————

    def test_tampered_license_is_rejected(self):
        tampered = json.dumps(_claims(expires="2037-12-13"), ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        self._write(_document(self.private, _claims(), payload_override=tampered))
        response = self._get()
        self.assertEqual(response.status_code, 503)
        self.assertIn("توقيع", response.json()["detail"])

    def test_license_signed_by_another_key_is_rejected(self):
        other, _ = _keypair()
        self._write(_document(other, _claims()))
        self.assertEqual(self._get().status_code, 503)

    # ————— الترخيص المنتهي يترفض —————

    def test_expired_license_is_rejected(self):
        expired = (date.today() - timedelta(days=1)).isoformat()
        self._write(_document(self.private, _claims(expires=expired)))
        response = self._get()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["reason"], "expired")
        self.assertIn("انتهى الترخيص", response.json()["detail"])

    # ————— الترخيص الغائب يترفض —————

    def test_missing_license_is_rejected(self):
        response = self._get()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["reason"], "missing")
        self.assertIn("غير موجود", response.json()["detail"])

    def test_unreadable_license_is_rejected(self):
        self._write(b"not json at all")
        response = self._get()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["reason"], "invalid")

    def test_license_bound_to_another_machine_is_rejected(self):
        self._write(_document(self.private, _claims(machine="machine-aaa")))
        with mock.patch.dict(os.environ, {"ERP_MACHINE_ID": "machine-bbb"}):
            response = self._get()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["reason"], "machine")

    # ————— صفحات المتصفح: 503 عربي لا صفحة خطأ إنجليزية —————

    def test_browser_gets_arabic_503_page(self):
        response = self._get(PROBE_PAGE)
        self.assertEqual(response.status_code, 503)
        self.assertIn("text/html", response["Content-Type"])
        page = response.content.decode("utf-8")
        self.assertIn('dir="rtl"', page)
        self.assertIn('lang="ar"', page)
        self.assertIn("البرنامج غير مرخّص", page)
        self.assertIn("license.json", page)

    def test_api_gets_arabic_json(self):
        response = self._get(PROBE_API)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["code"], "license_invalid")

    # ————— لا كسر للتطوير: DEBUG=true يتخطى —————

    def test_debug_skips_enforcement(self):
        with self._settings(DEBUG=True):
            self.assertEqual(self.client.get(PROBE_API).status_code, 404)

    # ————— لا كسر للاختبارات: وضع الاختبار يتخطى —————

    def test_testing_setting_skips_enforcement(self):
        with self._settings(TESTING=True):
            self.assertEqual(self.client.get(PROBE_API).status_code, 404)

    def test_test_argv_skips_enforcement(self):
        with mock.patch("sys.argv", ["manage.py", "test"]):
            with self._settings():
                self.assertEqual(self.client.get(PROBE_API).status_code, 404)

    # ————— مفتاح إيقاف صريح —————

    def test_explicit_disable_skips_enforcement(self):
        with self._settings(LICENSE_ENFORCEMENT=False):
            self.assertEqual(self.client.get(PROBE_API).status_code, 404)

    # ————— الكاش: لا قراءة ولا تحقق على كل طلب —————

    def test_repeated_requests_reuse_cached_result(self):
        self._write(_document(self.private, _claims()))
        with mock.patch.object(
            license_gate.licensing, "check_license", wraps=license_gate.licensing.check_license
        ) as check:
            with self._settings():
                for _ in range(4):
                    self.assertEqual(self.client.get(PROBE_API).status_code, 404)
        self.assertEqual(check.call_count, 1)

    def test_cache_expires_after_ttl(self):
        self._write(_document(self.private, _claims()))
        with mock.patch.object(
            license_gate.licensing, "check_license", wraps=license_gate.licensing.check_license
        ) as check:
            with self._settings(LICENSE_CACHE_SECONDS=0):
                for _ in range(3):
                    self.client.get(PROBE_API)
        self.assertEqual(check.call_count, 3)

    def test_replaced_license_file_is_picked_up_within_ttl(self):
        self._write(_document(self.private, _claims()))
        with self._settings():
            self.assertEqual(self.client.get(PROBE_API).status_code, 404)
            expired = (date.today() - timedelta(days=1)).isoformat()
            self._write(_document(self.private, _claims(expires=expired)))
            self.assertEqual(self.client.get(PROBE_API).status_code, 503)

    # ————— الأوامر الإدارية لا تتأثر —————

    def test_management_commands_are_skipped(self):
        with self._settings():
            with mock.patch("sys.argv", ["manage.py", "collectstatic", "--noinput"]):
                self.assertEqual(license_gate.skip_reason(), "command")
            with mock.patch("sys.argv", SERVER_ARGV):
                self.assertEqual(license_gate.skip_reason(), "")
