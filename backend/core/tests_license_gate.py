"""اختبارات بوابة الترخيص داخل التطبيق (core/license_gate.py).

العقد الجديد (قرار أحمد، ١٧ ديسمبر ٢٠٢٦): **بيانات العميل لا تُحبس مقابل
فلوس**. الترخيص المنتهي أو الناقص أو التالف يعني وضع القراءة فقط:

  * القراءة تمرّ دائمًا (GET/HEAD/OPTIONS).
  * الكتابة تُردّ ٤٠٣ برسالة عربية.
  * النسخ الاحتياطي والاسترجاع والتصدير والدخول وتركيب الترخيص تمرّ دائمًا.
  * التصفير (reset) لا يمرّ في وضع القراءة فقط.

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
from django.test import SimpleTestCase, TestCase, override_settings

from core import entitlements, license_gate

SERVER_ARGV = ["manage.py", "runserver", "127.0.0.1:8000"]
# مسارات غير موجودة: 404 تعني أن البوابة سمحت بالطلب، و403 تعني أنها ردّته.
PROBE_API = "/api/__license_gate_probe__/"
PROBE_PAGE = "/dashboard/"
PROBE_BACKUP = "/api/backup/__license_gate_probe__/"
PROBE_SETUP = "/api/setup/__license_gate_probe__/"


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
    """البوابة في ظرف الخادم: سليم = كل شيء، وغير سليم = قراءة فقط."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.license_path = Path(self.tmp.name) / "license" / "license.json"
        self.license_path.parent.mkdir(parents=True, exist_ok=True)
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

    def _post(self, path=PROBE_API, **headers):
        with self._settings():
            return self.client.post(path, **headers)

    def _expired(self):
        self._write(_document(self.private, _claims(expires=(date.today() - timedelta(days=1)).isoformat())))

    # ————— ترخيص سليم يعدي كله —————

    def test_valid_license_passes(self):
        self._write(_document(self.private, _claims()))
        self.assertEqual(self._get().status_code, 404)
        self.assertEqual(self._post().status_code, 404)

    def test_valid_license_has_no_read_only_header(self):
        self._write(_document(self.private, _claims()))
        response = self._get()
        self.assertNotIn("X-License-Mode", response)

    # ————— الترخيص المعدّل: قراءة فقط، لا توقيع مقبول —————

    def test_tampered_license_is_read_only(self):
        tampered = json.dumps(_claims(expires="2037-12-13"), ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        self._write(_document(self.private, _claims(), payload_override=tampered))
        response = self._get()
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response["X-License-Mode"], "read-only")
        self.assertEqual(response["X-License-Reason"], "invalid")
        self.assertEqual(self._post().status_code, 403)

    def test_license_signed_by_another_key_is_read_only(self):
        other, _ = _keypair()
        self._write(_document(other, _claims()))
        response = self._get()
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response["X-License-Reason"], "invalid")
        self.assertEqual(self._post().status_code, 403)

    # ————— المنتهي: قراءة فقط، وبيانات العميل مقروءة —————

    def test_expired_license_allows_reading(self):
        self._expired()
        response = self._get(PROBE_API)
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response["X-License-Mode"], "read-only")
        self.assertEqual(response["X-License-Reason"], "expired")

    def test_expired_license_blocks_writing(self):
        self._expired()
        response = self._post()
        self.assertEqual(response.status_code, 403)
        body = response.json()
        self.assertEqual(body["code"], "license_read_only")
        self.assertEqual(body["reason"], "expired")
        self.assertIn("انتهى الترخيص", body["detail"])

    # ————— النسخ والاسترجاع والتصدير: مسموحة دائمًا —————

    def test_backup_and_export_writes_stay_open_when_expired(self):
        self._expired()
        for path in (
            "/api/backup/restore/",
            "/api/backup/restore/confirm/",
            "/api/backup/company-backups/",
            "/api/backup/company-backups/7/restore/",
            "/api/backup/company-backups/upload-restore/",
            "/api/backup/settings/",
            "/api/import_export/export/",
        ):
            method = "PUT" if path.endswith("/settings/") else "POST"
            self.assertTrue(license_gate.read_only_allows(method, path), path)

    def test_reset_is_not_open_when_expired(self):
        self._expired()
        for path in ("/api/backup/reset/request/", "/api/backup/reset/confirm/"):
            self.assertFalse(license_gate.read_only_allows("POST", path), path)

    def test_backup_schedule_writes_are_not_open(self):
        """جدول النسخ كتابة إعداد، لا نسخة: يبقى مقفولًا في وضع القراءة فقط."""
        self.assertFalse(license_gate.read_only_allows("POST", "/api/backup/schedules/"))
        self.assertFalse(license_gate.read_only_allows("DELETE", "/api/backup/schedules/3/"))

    def test_business_writes_are_not_open(self):
        for path in (
            "/api/accounting/invoices/",
            "/api/core/users/",
            "/api/core/branches/",
            "/api/import_export/import/",
            "/api/import_export/upload/",
        ):
            self.assertFalse(license_gate.read_only_allows("POST", path), path)

    def test_license_install_and_login_stay_open_when_expired(self):
        self._expired()
        # المسار بالحرف: أي مسار آخر تحت /api/setup/ يبقى مقفولًا (لا بادئات).
        self.assertTrue(license_gate.read_only_allows("POST", "/api/setup/"))
        self.assertEqual(self._post(PROBE_SETUP).status_code, 403)
        for path in (
            "/api/auth/login/",
            "/api/auth/mfa/verify/",
            "/api/auth/reset-password/",
        ):
            self.assertTrue(license_gate.read_only_allows("POST", path), path)

    def test_every_allowed_rule_resolves_to_a_real_route(self):
        """قاعدة تشير إلى مسار غير موجود = باب وهمي؛ ومسار أُعيدت تسميته = باب مقفول.

        الاختبار يربط القائمة بجدول المسارات الفعلي، فلا تنحرف صامتة.
        """
        from django.urls import Resolver404, resolve

        for method, pattern in license_gate._READ_ONLY_RULES:
            sample = pattern.replace("\\d+", "1").replace("[^/]+", "backup.bak").replace("/?", "/")
            self.assertFalse(sample.endswith("?"), sample)
            try:
                resolve(sample)
            except Resolver404:  # noqa: PERF203 — رسالة الفشل تحمل المسار نفسه
                self.fail(f"قاعدة {method} {pattern} لا تقابل مسارًا حقيقيًا: {sample}")

    # ————— الغائب والتالف: قراءة فقط كذلك —————

    def test_missing_license_is_read_only(self):
        response = self._get()
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response["X-License-Reason"], "missing")
        self.assertEqual(self._post().status_code, 403)

    def test_unreadable_license_is_read_only(self):
        self._write(b"not json at all")
        response = self._get()
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response["X-License-Reason"], "invalid")

    def test_license_bound_to_another_machine_is_read_only(self):
        self._write(_document(self.private, _claims(machine="machine-aaa")))
        with mock.patch.dict(os.environ, {"ERP_MACHINE_ID": "machine-bbb"}):
            response = self._get()
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response["X-License-Reason"], "machine")
        with mock.patch.dict(os.environ, {"ERP_MACHINE_ID": "machine-bbb"}):
            self.assertEqual(self._post().status_code, 403)

    # ————— الرد نفسه: عربي ومفهوم —————

    def test_blocked_browser_write_gets_arabic_page(self):
        self._expired()
        response = self._post(PROBE_PAGE)
        self.assertEqual(response.status_code, 403)
        self.assertIn("text/html", response["Content-Type"])
        page = response.content.decode("utf-8")
        self.assertIn('dir="rtl"', page)
        self.assertIn('lang="ar"', page)
        self.assertIn("وضع القراءة فقط", page)
        self.assertIn("النسخ الاحتياطي والاسترجاع", page)

    def test_blocked_api_write_gets_arabic_json(self):
        self._expired()
        response = self._post(PROBE_API)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["code"], "license_read_only")

    # ————— ساعة الجهاز: إرجاعها لا يمدّ الترخيص ولا يحبس البيانات —————

    def test_clock_rollback_switches_to_read_only(self):
        self._write(_document(self.private, _claims()))
        state = license_gate.clock_state_path(self.license_path)
        future = (date.today() + timedelta(days=30)).isoformat()
        state.write_text(json.dumps({"last_seen": future}), encoding="utf-8")
        response = self._get()
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response["X-License-Reason"], "clock")
        self.assertEqual(self._post().status_code, 403)

    def test_small_clock_drift_is_tolerated(self):
        self._write(_document(self.private, _claims()))
        state = license_gate.clock_state_path(self.license_path)
        near = (date.today() + timedelta(days=1)).isoformat()
        state.write_text(json.dumps({"last_seen": near}), encoding="utf-8")
        self.assertEqual(self._get().status_code, 404)

    def test_clock_watermark_advances(self):
        self._write(_document(self.private, _claims()))
        self._get()
        state = license_gate.clock_state_path(self.license_path)
        self.assertTrue(state.is_file())
        self.assertEqual(json.loads(state.read_text(encoding="utf-8"))["last_seen"], date.today().isoformat())

    # ————— لا كسر للتطوير ولا للاختبارات ولا لمفتاح الإيقاف —————

    def test_debug_does_not_skip_enforcement(self):
        """DEBUG لم يبق مفتاح تخطي: ملف .env ملك العميل، وكان يفتح البوابة له.

        بدون ترخيص سليم، الكتابة تُردّ ٤٠٣ حتى مع DEBUG=true.
        """
        with self._settings(DEBUG=True):
            self.assertEqual(self.client.post(PROBE_API).status_code, 403)

    def test_testing_setting_skips_enforcement(self):
        with self._settings(TESTING=True):
            self.assertEqual(self.client.post(PROBE_API).status_code, 404)

    def test_test_argv_skips_enforcement(self):
        with mock.patch("sys.argv", ["manage.py", "test"]):
            with self._settings():
                self.assertEqual(self.client.post(PROBE_API).status_code, 404)

    def test_explicit_disable_skips_enforcement(self):
        with self._settings(LICENSE_ENFORCEMENT=False):
            self.assertEqual(self.client.post(PROBE_API).status_code, 404)

    # ————— الكاش: لا قراءة ولا تحقق على كل طلب، وبسقف عمر —————

    def test_repeated_requests_reuse_cached_result(self):
        self._write(_document(self.private, _claims()))
        with mock.patch.object(
            license_gate.licensing, "evaluate_file", wraps=license_gate.licensing.evaluate_file
        ) as evaluate:
            with self._settings():
                for _ in range(4):
                    self.assertEqual(self.client.get(PROBE_API).status_code, 404)
        self.assertEqual(evaluate.call_count, 1)

    def test_cache_expires_after_ttl(self):
        self._write(_document(self.private, _claims()))
        with mock.patch.object(
            license_gate.licensing, "evaluate_file", wraps=license_gate.licensing.evaluate_file
        ) as evaluate:
            with self._settings(LICENSE_CACHE_SECONDS=0):
                for _ in range(3):
                    self.client.get(PROBE_API)
        self.assertEqual(evaluate.call_count, 3)

    def test_cache_ttl_has_a_ceiling(self):
        """كاش بلا سقف كان يُبقي ترخيصًا منتهيًا «سليمًا» في الذاكرة."""
        self._write(_document(self.private, _claims()))
        with mock.patch.object(
            license_gate.licensing, "evaluate_file", wraps=license_gate.licensing.evaluate_file
        ) as evaluate:
            with self._settings(LICENSE_CACHE_SECONDS=100000):
                # سقف صفري: لو كان العمر المطلوب (100000) هو المُطبَّق لما أُعيد الفحص.
                with mock.patch.object(license_gate, "MAX_CACHE_SECONDS", 0):
                    self.client.get(PROBE_API)
                    self.client.get(PROBE_API)
        self.assertEqual(evaluate.call_count, 2)

    def test_replaced_license_file_is_picked_up_within_ttl(self):
        self._write(_document(self.private, _claims()))
        with self._settings():
            self.assertEqual(self.client.get(PROBE_API).status_code, 404)
            expired = (date.today() - timedelta(days=1)).isoformat()
            self._write(_document(self.private, _claims(expires=expired)))
            response = self.client.get(PROBE_API)
            self.assertEqual(response["X-License-Reason"], "expired")

    # ————— الأوامر الإدارية لا تتأثر —————

    def test_management_commands_are_skipped(self):
        with self._settings():
            with mock.patch("sys.argv", ["manage.py", "collectstatic", "--noinput"]):
                self.assertEqual(license_gate.skip_reason(), "command")
            with mock.patch("sys.argv", SERVER_ARGV):
                self.assertEqual(license_gate.skip_reason(), "")

    # ————— كل ما ليس GET/HEAD/OPTIONS يُعدّ كتابة —————

    def test_only_safe_methods_pass_outside_the_allowlist(self):
        for method in ("GET", "HEAD", "OPTIONS"):
            self.assertTrue(license_gate.read_only_allows(method, "/api/accounting/invoices/"))
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            self.assertFalse(license_gate.read_only_allows(method, "/api/accounting/invoices/"))


class ClientPackageEnforcementTests(SimpleTestCase):
    """حزمة العميل: البوابة واجبة دائمًا، ولا يفتحها مفتاح في .env.

    `.env` ملك العميل، فكان `DEBUG=true` أو `LICENSE_ENFORCEMENT=off` فيه
    يفتح التطبيق بلا ترخيص. ملف التشغيل يضبط `ERP_CLIENT_PACKAGE=1`، ومن هنا
    تُفرض البوابة بلا استثناء.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.license_path = Path(self.tmp.name) / "license" / "license.json"
        self.license_path.parent.mkdir(parents=True, exist_ok=True)
        argv = mock.patch("sys.argv", SERVER_ARGV)
        argv.start()
        self.addCleanup(argv.stop)
        license_gate.reset_cache()
        self.addCleanup(license_gate.reset_cache)

    def _client(self):
        patcher = mock.patch.dict(os.environ, {"ERP_CLIENT_PACKAGE": "1"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def _not_client(self):
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        os.environ.pop("ERP_CLIENT_PACKAGE", None)
        self.addCleanup(patcher.stop)

    def test_debug_does_not_open_the_gate(self):
        self._client()
        with override_settings(
            DEBUG=True, TESTING=False, LICENSE_ENFORCEMENT=True, LICENSE_FILE=str(self.license_path)
        ):
            self.assertEqual(license_gate.skip_reason(), "")

    def test_env_switch_does_not_open_the_gate_in_a_client_package(self):
        self._client()
        with override_settings(
            DEBUG=False, TESTING=False, LICENSE_ENFORCEMENT=False, LICENSE_FILE=str(self.license_path)
        ):
            self.assertEqual(license_gate.skip_reason(), "")

    def test_entitlements_are_enforced_in_a_client_package(self):
        """حدود الأنشطة والفروع والمستخدمين تُفرض داخل حزمة العميل بلا مفتاح."""
        self._client()
        with override_settings(TESTING=False, LICENSE_ENFORCEMENT=False):
            self.assertTrue(entitlements.enforcement_on())

    def test_debug_no_longer_skips_outside_a_client_package(self):
        """DEBUG كان مفتاح تخطي عامًا؛ صار لا يفتح البوابة في أي تشغيل."""
        self._not_client()
        with override_settings(
            DEBUG=True, TESTING=False, LICENSE_ENFORCEMENT=True, LICENSE_FILE=str(self.license_path)
        ):
            self.assertEqual(license_gate.skip_reason(), "")

    def test_explicit_switch_still_works_on_the_owner_machine(self):
        """جهاز المالك: الإيقاف الصريح يبقى، وإلا لزم ترخيص لكل جهاز تطوير."""
        self._not_client()
        with override_settings(
            DEBUG=False, TESTING=False, LICENSE_ENFORCEMENT=False, LICENSE_FILE=str(self.license_path)
        ):
            self.assertEqual(license_gate.skip_reason(), "disabled")

    def test_tests_still_skip_inside_a_client_package(self):
        self._client()
        with override_settings(TESTING=True, LICENSE_ENFORCEMENT=True, LICENSE_FILE=str(self.license_path)):
            self.assertEqual(license_gate.skip_reason(), "testing")


class LicenseStatusEndpointTests(TestCase):
    """`GET /api/license/status/`: سبب مفهوم + تاريخ + مسار التجديد (البند ٤)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.license_path = Path(self.tmp.name) / "license" / "license.json"
        self.license_path.parent.mkdir(parents=True, exist_ok=True)
        self.private, self.public_pem = _keypair()
        patcher = mock.patch.object(license_gate.license_key, "PUBLIC_KEY_PEM", self.public_pem)
        patcher.start()
        self.addCleanup(patcher.stop)
        argv = mock.patch("sys.argv", SERVER_ARGV)
        argv.start()
        self.addCleanup(argv.stop)
        license_gate.reset_cache()
        self.addCleanup(license_gate.reset_cache)

    def _settings(self):
        return override_settings(
            DEBUG=False,
            TESTING=False,
            LICENSE_ENFORCEMENT=True,
            LICENSE_FILE=str(self.license_path),
            LICENSE_CACHE_SECONDS=0,
        )

    def _write(self, claims):
        self.license_path.write_bytes(_document(self.private, claims))

    def test_valid_licence_reports_days_left(self):
        self._write(_claims(expires=(date.today() + timedelta(days=10)).isoformat()))
        with self._settings():
            payload = license_gate.status_payload(force=True)
        self.assertTrue(payload["ok"])
        self.assertFalse(payload["read_only"])
        self.assertEqual(payload["days_left"], 10)
        self.assertIn("باقٍ", payload["message"])

    def test_expired_licence_says_read_only_and_where_to_renew(self):
        self._write(_claims(expires="2020-01-01"))
        with self._settings():
            payload = license_gate.status_payload(force=True)
        self.assertFalse(payload["ok"])
        self.assertTrue(payload["read_only"])
        self.assertIn("انتهى الترخيص في 2020-01-01", payload["message"])
        self.assertIn("قراءة فقط", payload["message"])
        self.assertIn("مزوّد البرنامج", payload["message"])
        self.assertNotIn("path", payload["renewal"], "مسار ملف الترخيص لا يُعرض للعميل")

    def test_missing_licence_is_read_only_not_a_crash(self):
        with self._settings():
            payload = license_gate.status_payload(force=True)
        self.assertFalse(payload["ok"])
        self.assertIn("لا يوجد ترخيص", payload["message"])

    def test_endpoint_answers_without_authentication(self):
        self._write(_claims())
        with self._settings():
            response = self.client.get("/api/license/status/")
        self.assertEqual(response.status_code, 200, response.content[:400])
        body = response.json()
        self.assertIn("message", body)
        self.assertIn("renewal", body)
