# -*- coding: utf-8 -*-
"""الحزمة تحمل كودًا فقط: لا كلمة سر قاعدة ولا مفاتيح (قرار المالك).

`New-ClientPackage` كان يكتب `db_password` في `system\\client.json`، فأي نسخة
من الحزمة على فلاشة أو في إيميل تحمل سرًّا. الحل ليس تشفير الحزمة (Compress-Archive
لا يدعمه، وفكّها يحتاج أداة قبل التثبيت — يضرب «دوسة واحدة»)، بل أن تُولَّد
الأسرار على جهاز العميل وقت التثبيت، والباقي كود.
"""

import json
import pathlib
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parents[1]
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))

import verify_package  # noqa: E402

TOOLKIT_LIB = REPO / "tools" / "owner-toolkit" / "lib"
PACKAGE_PS1 = TOOLKIT_LIB / "Admrail-Package.ps1"
CLIENT_PS1 = TOOLKIT_LIB / "Admrail-Client.ps1"


def package_ps1():
    return PACKAGE_PS1.read_bytes().decode("utf-8-sig")


def client_ps1():
    return CLIENT_PS1.read_bytes().decode("utf-8-sig")


class NoSecretsInThePackageTests(unittest.TestCase):
    def test_client_json_has_no_password_field(self):
        body = package_ps1()
        block = body[body.index("$clientConfig = [ordered]@{") : body.index("($clientConfig | ConvertTo-Json")]
        self.assertNotIn("db_password", block, "كلمة سر القاعدة لا تُكتب في client.json")

    def test_packager_warns_when_a_password_is_passed(self):
        body = package_ps1()
        self.assertIn("كلمة سر القاعدة لا تُكتب في الحزمة", body)

    def test_packager_still_keeps_non_secret_connection_defaults(self):
        body = package_ps1()
        block = body[body.index("$clientConfig = [ordered]@{") : body.index("($clientConfig | ConvertTo-Json")]
        for field in ("db_host", "db_port", "db_name", "db_user"):
            with self.subTest(field=field):
                self.assertIn(field, block)

    def test_toolkit_tree_check_refuses_a_secret_in_client_json(self):
        body = package_ps1()
        self.assertIn("client.json يحمل سرًّا", body)

    def test_client_generates_the_database_password_locally(self):
        body = client_ps1()
        self.assertIn("Get-ClientDatabasePasswordFromEnv", body)
        self.assertIn("New-UrlSafeSecret -Bytes 24", body)

    def test_client_reuses_the_password_from_env(self):
        body = client_ps1()
        block = body[body.index("function Get-ClientDatabasePasswordFromEnv"):]
        block = block[: block.index("\nfunction ")]
        self.assertIn("DATABASE_URL=", block, "الكلمة تُقرأ من .env الموجود بدل توليد كلمة تكسر الدور")


class VerifyPackageRuleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)

    def _write(self, payload):
        (self.root / "system").mkdir(exist_ok=True)
        (self.root / "system" / "client.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    def test_clean_client_json_passes(self):
        self._write({"exe": "erp-backend.exe", "port": 8000, "db_host": "127.0.0.1", "db_name": "erp_v3"})
        self.assertEqual(verify_package.check_client_config(self.root), [])

    def test_password_field_fails(self):
        self._write({"port": 8000, "db_password": "hunter2hunter2"})
        problems = verify_package.check_client_config(self.root)
        self.assertTrue(any("db_password" in p for p in problems), problems)

    def test_secret_key_field_fails(self):
        self._write({"field_encryption_key": "x" * 44})
        problems = verify_package.check_client_config(self.root)
        self.assertTrue(any("field_encryption_key" in p for p in problems), problems)

    def test_database_url_with_password_fails(self):
        self._write({"database_url": "postgresql://erp:secret@127.0.0.1:5432/erp_v3"})
        problems = verify_package.check_client_config(self.root)
        self.assertTrue(any("رابط قاعدة" in p for p in problems), problems)

    def test_unreadable_client_json_fails(self):
        (self.root / "system").mkdir(exist_ok=True)
        (self.root / "system" / "client.json").write_text("{not json", encoding="utf-8")
        problems = verify_package.check_client_config(self.root)
        self.assertTrue(any("غير مقروء" in p for p in problems), problems)

    def test_generic_secret_scan_also_catches_it(self):
        self._write({"db_password": "hunter2hunter2"})
        problems = verify_package.scan_secrets(self.root)
        self.assertTrue(problems, "البوابة العامة للأسرار يجب أن ترصد كلمة السر أيضًا")

    def test_main_reports_the_new_check(self):
        import io
        from contextlib import redirect_stdout

        self._write({"db_password": "hunter2hunter2"})
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            verify_package.main(["--dir", str(self.root)])
        self.assertIn("client.json", buffer.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=2)
