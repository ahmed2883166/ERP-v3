#!/usr/bin/env python3
"""اختبارات بوابة التسليم: ما يمنع حزمة من الوصول إلى عميل.

بند ٢٤ (verify_package يمرّر حزمة لا تعمل) وبند ٣٢ (فحص الأسرار يتسرب) في
مراجعة ١٨ ديسمبر ٢٠٢٦. كل فحص هنا كان يمرّر حزمة تحمل عيبًا حقيقيًا.

التشغيل:
    python build/package/test_delivery_guard.py
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import package_client  # noqa: E402
import verify_package  # noqa: E402

GOOD_ENV = {
    "DATABASE_URL": "postgresql://erp:S3cret-Pass@127.0.0.1:5432/erp_v3",
    "SECRET_KEY": "x" * 60,
    "FIELD_ENCRYPTION_KEY": "F" * 44,
    "BACKUP_ENCRYPTION_KEY": "B" * 44,
    "DEBUG": "false",
    "SECURE_COOKIES": "false",
    "SESSION_COOKIE_SAMESITE": "Lax",
    "CORS_ALLOWED_ORIGINS": "http://127.0.0.1:8000",
    "ALLOWED_HOSTS": "127.0.0.1,localhost",
    "PORT": "8000",
}


class CheckEnvTests(unittest.TestCase):
    """إعدادات العميل: ما كان يمرّ بلا فشل وكان يعطّل التثبيت."""

    def test_good_env_passes(self):
        self.assertEqual(verify_package.check_env(dict(GOOD_ENV)), [])

    def test_change_me_database_url_is_refused(self):
        env = dict(GOOD_ENV, DATABASE_URL="postgresql://erp:CHANGE_ME@127.0.0.1:5432/erp_v3")
        self.assertTrue(any("CHANGE_ME" in problem for problem in verify_package.check_env(env)))

    def test_wildcard_allowed_hosts_is_refused(self):
        env = dict(GOOD_ENV, ALLOWED_HOSTS="*")
        self.assertTrue(any("ALLOWED_HOSTS" in problem for problem in verify_package.check_env(env)))

    def test_missing_field_key_is_refused(self):
        env = dict(GOOD_ENV, FIELD_ENCRYPTION_KEY="")
        self.assertTrue(any("FIELD_ENCRYPTION_KEY" in problem for problem in verify_package.check_env(env)))

    def test_missing_backup_key_is_refused(self):
        env = dict(GOOD_ENV, BACKUP_ENCRYPTION_KEY="")
        self.assertTrue(any("BACKUP_ENCRYPTION_KEY" in problem for problem in verify_package.check_env(env)))

    def test_debug_true_is_refused(self):
        env = dict(GOOD_ENV, DEBUG="true")
        self.assertTrue(any("DEBUG" in problem for problem in verify_package.check_env(env)))


class SecretScanTests(unittest.TestCase):
    """بند ٣٢: أسرار كانت تمرّ لأن الأنماط ناقصة والملفات الثنائية متخطاة."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def _write(self, name: str, content: bytes):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def test_field_encryption_key_is_caught(self):
        self._write("system/.env", b"FIELD_ENCRYPTION_KEY=" + b"A" * 44 + b"\n")
        problems = verify_package.scan_secrets(self.root)
        self.assertTrue(any("تشفير الحقول" in problem for problem in problems), problems)

    def test_backup_encryption_key_is_caught(self):
        self._write("system/.env", b"BACKUP_ENCRYPTION_KEY=" + b"B" * 44 + b"\n")
        problems = verify_package.scan_secrets(self.root)
        self.assertTrue(any("تشفير النسخ" in problem for problem in problems), problems)

    def test_database_password_in_client_json_is_caught(self):
        self._write("system/client.json", b'{"db_user": "erp", "db_password": "Sup3rSecret"}\n')
        problems = verify_package.scan_secrets(self.root)
        self.assertTrue(any("قاعدة البيانات" in problem for problem in problems), problems)

    def test_private_key_inside_a_binary_is_caught(self):
        """الملفات الثنائية كانت متخطاة تمامًا — وهذا أخطر ما يتسرب."""
        self._write(
            "system/erp-backend.exe",
            b"MZ\x90\x00" + b"\x00" * 512 + b"-----BEGIN RSA PRIVATE KEY-----\nAAAA\n",
        )
        problems = verify_package.scan_secrets(self.root)
        self.assertTrue(any("مفتاح خاص" in problem for problem in problems), problems)

    def test_clean_package_has_no_secret_problems(self):
        self._write("system/client.json", b'{"db_user": "erp", "port": 8000}\n')
        self._write("system/VERSION.txt", b"ERP-v3\n")
        self.assertEqual(verify_package.scan_secrets(self.root), [])

    def test_oversized_file_is_reported_not_silently_skipped(self):
        self._write("system/huge.bin", b"\x00" * (verify_package.MAX_SCAN_BYTES + 1))
        problems = verify_package.scan_secrets(self.root)
        self.assertTrue(any("لم يُفحص" in problem for problem in problems), problems)


class ScriptEncodingTests(unittest.TestCase):
    """ترميز السكربتات: عطل أوقف تثبيتًا حقيقيًا عند العميل.

    PowerShell 5.1 يقرأ .ps1 بلا BOM بترميز النظام (ANSI) فيسقط عند أول نص
    عربي، وcmd.exe يكسر أول سطر إذا كان في الملف BOM. البوابة تمنع الاثنين.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def _write(self, name: str, content: bytes):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def test_arabic_ps1_without_bom_is_refused(self):
        self._write("start.ps1", "Write-Host 'مرحبا'".encode("utf-8"))
        problems = verify_package.check_script_encoding(self.root)
        self.assertTrue(any("PowerShell" in problem for problem in problems), problems)

    def test_arabic_ps1_with_bom_passes(self):
        self._write("start.ps1", b"\xef\xbb\xbf" + "Write-Host 'مرحبا'".encode("utf-8"))
        self.assertEqual(verify_package.check_script_encoding(self.root), [])

    def test_ascii_ps1_without_bom_is_refused(self):
        """القاعدة صارت دائمة: أي .ps1 بلا BOM مرفوض، ولو كان إنجليزيًا الآن.

        السبب حقيقي: ملف بلا BOM يُقرأ بترميز النظام، وأول سطر عربي يُضاف إليه
        لاحقًا يُسقط التثبيت عند العميل (رن ويندوز فشل هكذا).
        """
        self._write("start.ps1", b"Write-Host 'hello'")
        problems = verify_package.check_script_encoding(self.root)
        self.assertTrue(any("PowerShell" in problem for problem in problems), problems)

    def test_batch_with_bom_is_refused(self):
        self._write("run.cmd", b"\xef\xbb\xbf" + b"@echo off\r\necho hi\r\n")
        problems = verify_package.check_script_encoding(self.root)
        self.assertTrue(any("دفعي" in problem for problem in problems), problems)

    def test_batch_with_arabic_is_refused(self):
        """العربي في .cmd لا يُشحن: cmd.exe يقرأ الملف بصفحة ترميز النظام.

        العربي يُطبع من سكربت PowerShell المجاور، وهو الذي يحمل BOM.
        """
        self._write("run.cmd", "@echo off\r\nchcp 65001 >nul\r\necho مرحبا\r\n".encode("utf-8"))
        problems = verify_package.check_script_encoding(self.root)
        self.assertTrue(any("دفعي" in problem for problem in problems), problems)

    def test_shell_with_bom_is_refused(self):
        self._write("start.sh", b"\xef\xbb\xbf" + b"#!/bin/bash\necho hi\n")
        problems = verify_package.check_script_encoding(self.root)
        self.assertTrue(any("شل" in problem for problem in problems), problems)

    def test_shipped_templates_are_encoded_for_windows(self):
        """القوالب التي تُشحن فعلًا: .cmd بلا BOM، و.ps1 عربي بـBOM."""
        problems = verify_package.check_script_encoding(Path(verify_package.__file__).resolve().parent / "templates")
        self.assertEqual(problems, [])


class StructureTests(unittest.TestCase):
    """بند ٣: المثبّت داخل الحزمة، و`.env` ليس شرطًا."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        exe = "backend/erp-backend.exe" if os.name == "nt" else "backend/erp-backend"
        launcher = "start-admrail.ps1" if os.name == "nt" else "start-erp.sh"
        for name in (
            exe,
            "frontend/dist/index.html",
            "README-AR.txt",
            "VERSION.txt",
            "Start-Admrail.cmd",
            launcher,
            "Install-Admrail.cmd",
            "install-admrail.ps1",
            "install-backup-scheduler.ps1",
            "Check-Package.cmd",
            "Check-Package.ps1",
            verify_package.FINGERPRINT_NAME,
            "Uninstall-Admrail.cmd",
            "uninstall-admrail.ps1",
        ):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x", encoding="utf-8")
        for folder in ("license", "backups"):
            (self.root / folder).mkdir(parents=True, exist_ok=True)

    def test_complete_package_without_env_passes(self):
        problems = verify_package.check_structure(self.root)
        self.assertEqual(problems, [])

    def test_missing_installer_is_refused(self):
        (self.root / "install-admrail.ps1").unlink()
        problems = verify_package.check_structure(self.root)
        self.assertTrue(any("install-admrail.ps1" in problem for problem in problems), problems)

    def test_missing_license_folder_is_refused(self):
        (self.root / "license").rmdir()
        problems = verify_package.check_structure(self.root)
        self.assertTrue(any("license" in problem for problem in problems), problems)


class PackageEnvTests(unittest.TestCase):
    """بناء الحزمة: لا أسرار تسافر مع الحزمة."""

    def test_render_env_replaces_every_placeholder(self):
        text = package_client.render_env("postgresql://erp:x@127.0.0.1:5432/erp_v3", 8000)
        self.assertNotIn("__", text.replace("__", "", 0))
        self.assertNotIn("__SECRET_KEY__", text)
        self.assertNotIn("__DATABASE_URL__", text)
        self.assertIn("LICENSE_ENFORCEMENT=on", text)

    def test_render_env_generates_different_secrets_each_time(self):
        first = package_client.render_env("postgresql://erp:x@127.0.0.1:5432/erp_v3", 8000)
        second = package_client.render_env("postgresql://erp:x@127.0.0.1:5432/erp_v3", 8000)
        self.assertNotEqual(first, second)

    def test_package_without_env_is_the_default(self):
        """الافتراضي في main بلا --with-env: لا يُكتب .env داخل الحزمة."""
        source = Path(package_client.__file__).read_text(encoding="utf-8")
        self.assertIn("if opts.with_env:", source)
        self.assertIn("الحزمة بلا .env", source)


class LiveInstallGuardTests(unittest.TestCase):
    """م-٢: لا بناء ولا مسح فوق تثبيت حي (فيه .env أو بيانات)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    def test_live_install_with_env_is_refused_even_with_replace(self):
        target = self.base / "ERP-v3"
        (target / "system").mkdir(parents=True)
        (target / "system" / "client.json").write_text("{}", encoding="utf-8")
        (target / "system" / ".env").write_text("SECRET_KEY=x", encoding="utf-8")
        with self.assertRaises(package_client.OutputPathError):
            package_client.assert_output_path(target, allow_replace=True)

    def test_live_install_with_data_is_refused(self):
        target = self.base / "ERP-v3"
        (target / "data" / "media").mkdir(parents=True)
        with self.assertRaises(package_client.OutputPathError):
            package_client.assert_output_path(target, allow_replace=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
