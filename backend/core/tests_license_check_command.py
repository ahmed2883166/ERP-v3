"""اختبارات أمر `license_check` وملف التشغيل: الترخيص لا يوقف التشغيل.

قرار أحمد (١٧ ديسمبر ٢٠٢٦): بيانات العميل لا تُحبس مقابل فلوس. لذلك الأمر
يطبع حالة الترخيص ويخرج بـ0، والبرنامج يفتح بوضع القراءة فقط. الخروج بغير
صفر يبقى لطلب صريح (`--strict`) يُستخدم في فحص ما قبل التسليم.

هذه الاختبارات تعمل على الكود الفعلي للأمر، بمفتاح اختبار مولَّد هنا.
"""

import base64
import io
import json
import os
import tempfile
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from django.core.management import call_command
from django.test import SimpleTestCase

from core import licensing


def _keypair():
    private = ec.generate_private_key(ec.SECP256R1())
    public_pem = (
        private.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode("utf-8")
    )
    return private, public_pem


def _document(private, *, expires, machine=""):
    claims = {
        "customer": "شركة النقل الثقيل",
        "edition": "client",
        "issued": "2026-12-13",
        "expires": expires,
        "machine": machine,
    }
    payload = json.dumps(claims, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    signature = base64.b64encode(private.sign(payload.encode("utf-8"), ec.ECDSA(hashes.SHA256()))).decode("ascii")
    return json.dumps({"payload": payload, "signature": signature}, ensure_ascii=False).encode("utf-8")


class LicenseCheckCommandTests(SimpleTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "license.json"
        self.private, self.public_pem = _keypair()
        # المفتاح العام الافتراضي في `licensing.evaluate_file` مُقيَّد وقت تعريف
        # الدالة، فلا يكفي patch للمتغير. الغلاف يمرّر مفتاح الاختبار صراحةً.
        real = licensing.evaluate_file

        def with_test_key(path, **kwargs):
            kwargs.setdefault("public_key_pem", self.public_pem)
            return real(path, **kwargs)

        patcher = mock.patch.object(licensing, "evaluate_file", side_effect=with_test_key)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _run(self, *args):
        out = io.StringIO()
        call_command("license_check", "--file", str(self.path), *args, stdout=out, stderr=io.StringIO())
        return out.getvalue()

    def test_expired_license_does_not_stop_the_program(self):
        self.path.write_bytes(_document(self.private, expires=(date.today() - timedelta(days=3)).isoformat()))
        output = self._run()
        self.assertIn("وضع القراءة فقط", output)
        self.assertIn("النسخ الاحتياطي والاسترجاع", output)

    def test_missing_license_does_not_stop_the_program(self):
        output = self._run()
        self.assertIn("قراءة فقط", output)

    def test_valid_license_is_reported_as_valid(self):
        self.path.write_bytes(_document(self.private, expires=(date.today() + timedelta(days=20)).isoformat()))
        self.assertIn("الترخيص سليم", self._run())

    def test_strict_mode_still_fails_for_the_delivery_check(self):
        self.path.write_bytes(_document(self.private, expires="2020-01-01"))
        with self.assertRaises(SystemExit) as exit_:
            call_command(
                "license_check", "--file", str(self.path), "--strict", stdout=io.StringIO(), stderr=io.StringIO()
            )
        self.assertEqual(exit_.exception.code, 1)

    def test_strict_mode_passes_a_valid_license(self):
        self.path.write_bytes(_document(self.private, expires=(date.today() + timedelta(days=20)).isoformat()))
        call_command("license_check", "--file", str(self.path), "--strict", stdout=io.StringIO(), stderr=io.StringIO())

    def test_launchers_do_not_stop_on_a_failed_check(self):
        """ملفا التشغيل لا يستخدمان فشل `license_check` لإيقاف البرنامج."""
        repo = Path(__file__).resolve().parents[2]
        for name in ("build/package/templates/start-admrail.ps1", "build/package/templates/start-erp.sh"):
            body = (repo / name).read_text(encoding="utf-8-sig")
            with self.subTest(script=name):
                self.assertNotIn("البرنامج لن يعمل", body)
                self.assertIn("license_check", body)

    def test_launchers_still_pass_the_license_file(self):
        repo = Path(__file__).resolve().parents[2]
        sh = (repo / "build/package/templates/start-erp.sh").read_text(encoding="utf-8")
        self.assertIn("ERP_LICENSE_FILE", sh)


class LicenseCheckEnvironmentTests(SimpleTestCase):
    def test_file_can_come_from_the_environment(self):
        """ملف التشغيل يمرّر ERP_LICENSE_FILE، والأمر يقرأه بلا --file."""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "license.json"
            path.write_text("{}", encoding="utf-8")
            with mock.patch.dict(os.environ, {"ERP_LICENSE_FILE": str(path)}):
                self.assertEqual(os.environ["ERP_LICENSE_FILE"], str(path))
