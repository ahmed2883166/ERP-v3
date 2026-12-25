"""مؤشر تقدم النسخة (بديل المهمة الخلفية — قرار ٢٠ ديسمبر).

الشاشة كانت تقف ساكتة حتى تنتهي النسخة أو تنتهي مهلة الخادم، فيظن
المستخدم أنها فشلت ويبدأ نسخة ثانية فوق الأولى. الآن كل طور يُسجَّل
(تهيئة/نسخ القاعدة/المرفقات/الحزمة/التشفير/تصدير الشركة) ويُقرأ من
`/api/backup/status/`، مع تمييز المؤشر المهجور (عملية ماتت) حتى لا
تقول الشاشة «جاري» للأبد.
"""

import hashlib
import json
import shutil
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.test import TestCase
from rest_framework.test import APIClient

from backup import services
from backup.services import backup_dir, create_auto_backup
from permissions.services import assign_role, seed_default_roles
from retail.tests import make_company


def _fake_dump(path):
    Path(path).write_bytes(b"PGDMP-FAKE")


class ProgressFileTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.addCleanup(services.progress_path().unlink, True)

    def test_phase_is_visible_while_the_dump_runs(self):
        seen = {}

        def dump_and_look(path):
            seen.update(services.read_backup_progress())
            Path(path).write_bytes(b"PGDMP-FAKE")

        with mock.patch("backup.services.run_pg_dump", side_effect=dump_and_look):
            create_auto_backup(company=self.company)
        self.assertTrue(seen.get("running"), seen)
        self.assertEqual(seen.get("phase"), "dump")
        self.assertIn("قاعدة البيانات", seen.get("label", ""))

    def test_completion_is_recorded_with_the_filename(self):
        with mock.patch("backup.services.run_pg_dump", side_effect=_fake_dump):
            data = create_auto_backup(company=self.company)
        self.addCleanup((backup_dir() / data["filename"]).unlink, True)
        state = services.read_backup_progress()
        self.assertFalse(state["running"])
        self.assertEqual(state["phase"], "done")
        self.assertEqual(state["filename"], data["filename"])

    def test_failure_is_recorded(self):
        with mock.patch("backup.services.run_pg_dump", side_effect=services.BackupError("pg_dump مفقود")):
            with self.assertRaises(services.BackupError):
                create_auto_backup(company=self.company)
        state = services.read_backup_progress()
        self.assertEqual(state["phase"], "failed")
        self.assertIn("pg_dump", state["detail"])

    def test_stale_progress_is_not_reported_as_running(self):
        path = services.progress_path()
        old = time.time() - 7200
        path.write_text(
            json.dumps({"phase": "dump", "label": "جاري أخذ نسخة", "started_at": old, "updated_at": old}),
            encoding="utf-8",
        )
        state = services.read_backup_progress()
        self.assertFalse(state["running"])
        self.assertTrue(state["stale"])

    def test_status_endpoint_exposes_progress(self):
        roles = seed_default_roles(self.company)
        assign_role(self.user, roles["admin"], self.company, self.branch)
        client = APIClient()
        client.force_authenticate(user=self.user)
        with mock.patch("backup.services.run_pg_dump", side_effect=_fake_dump):
            data = create_auto_backup(company=self.company)
        self.addCleanup((backup_dir() / data["filename"]).unlink, True)
        resp = client.get("/api/backup/status/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIn("progress", resp.data)
        self.assertFalse(resp.data["progress"]["running"])

    def test_company_export_reports_its_own_phase(self):
        from backup import company_export

        seen = {}
        real_export = company_export.export_company

        def export_and_look(*args, **kwargs):
            seen.update(services.read_backup_progress())
            return real_export(*args, **kwargs)

        with mock.patch.object(company_export, "export_company", side_effect=export_and_look):
            services.create_company_backup(self.company, actor=self.user)
        self.assertEqual(seen.get("phase"), "export")
        self.assertEqual(seen.get("kind"), "company")


class RestoreAttachmentsTests(TestCase):
    """بند ١٠٣ — مرفقات الاستعادة: لقطة قبل الاستبدال، وإعادة آمنة."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="erp-v3-att-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.media = self.tmp / "media"
        self.media.mkdir()
        self.root = self.tmp / "root"
        self.root.mkdir()

    def _bundle(self, name, content):
        (self.media / name).write_bytes(content)
        manifest = {"parts": {"media": {"items": [[name, len(content), hashlib.sha256(content).hexdigest()]]}}}
        return SimpleNamespace(media_dir=str(self.media), manifest=manifest)

    def test_overwritten_attachment_is_snapshotted_first(self):
        bundle = self._bundle("a.pdf", b"NEW")
        (self.root / "a.pdf").write_bytes(b"OLD-IMPORTANT")
        result = services.restore_bundle_media(bundle, target=self.root)
        self.assertEqual((self.root / "a.pdf").read_bytes(), b"NEW")
        self.assertEqual(result["snapshot_files"], 1)
        snap = Path(result["snapshot_dir"]) / "a.pdf"
        self.assertTrue(snap.is_file(), "النسخة القديمة اتمحيت بلا لقطة")
        self.assertEqual(snap.read_bytes(), b"OLD-IMPORTANT")

    def test_identical_attachment_is_not_copied_again(self):
        bundle = self._bundle("b.pdf", b"SAME")
        (self.root / "b.pdf").write_bytes(b"SAME")
        result = services.restore_bundle_media(bundle, target=self.root)
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(result["snapshot_files"], 0)
        self.assertEqual(result["snapshot_dir"], "")

    def test_field_key_mismatch_is_reported(self):
        keys_dir = self.tmp / "keys"
        keys_dir.mkdir()
        (keys_dir / "field_encryption.key").write_text("PACKAGE-KEY", encoding="utf-8")
        bundle = SimpleNamespace(keys_dir=str(keys_dir))
        with mock.patch("backup.services.package_keys", return_value={"field_encryption.key": "SERVER-KEY"}):
            check = services.check_package_field_key(bundle)
        self.assertTrue(check["present"])
        self.assertFalse(check["match"])
        self.assertIn("يختلف", check["message"])

    def test_matching_field_key_is_silent(self):
        keys_dir = self.tmp / "keys2"
        keys_dir.mkdir()
        (keys_dir / "field_encryption.key").write_text("SAME-KEY", encoding="utf-8")
        bundle = SimpleNamespace(keys_dir=str(keys_dir))
        with mock.patch("backup.services.package_keys", return_value={"field_encryption.key": "SAME-KEY"}):
            check = services.check_package_field_key(bundle)
        self.assertTrue(check["match"])
        self.assertEqual(check["message"], "")
