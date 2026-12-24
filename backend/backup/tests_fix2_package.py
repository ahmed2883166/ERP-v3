"""اختبارات دفعة 2 حزمة/نسخ: باقي العالي بعد دفعة 1."""

import importlib.util
import os
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from backup import package, services
from backup.middleware import MaintenanceWriteGateMiddleware
from backup.models import BackupRun, CompanyBackup, RestoreRequest
from core.services import create_company_with_setup
from core.testing import unique_company_name


class PackageConsistencyTests(SimpleTestCase):
    def _build(self, media_files, media_root):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        dump = root / "db.dump"
        dump.write_bytes(b"PGDMP-fake")
        manifest = package.build_package(
            root / "pkg.tar",
            db_dump=dump,
            media_root=media_root,
            media_files=media_files,
            license_file=None,
            keys={"field_encryption.key": "k"},
            database="erp_v3",
            company_id=7,
            app_version="1.2.3",
        )
        return manifest

    def test_file_added_during_build_is_named_in_missing(self):
        with tempfile.TemporaryDirectory() as media:
            root = Path(media)
            (root / "a.txt").write_bytes(b"aaa")
            (root / "b.txt").write_bytes(b"bbb")  # ظهر بعد الجرد الأول
            manifest = self._build([("a.txt", 3)], root)
            self.assertFalse(manifest["complete"])
            self.assertTrue(any("b.txt" in item for item in manifest["missing"]))

    def test_size_mismatch_during_build_is_named_in_missing(self):
        with tempfile.TemporaryDirectory() as media:
            root = Path(media)
            (root / "a.txt").write_bytes(b"aaa")
            manifest = self._build([("a.txt", 999)], root)
            self.assertTrue(any("تغيّر أثناء بناء الحزمة" in item for item in manifest["missing"]))

    def test_summary_carries_identity(self):
        with tempfile.TemporaryDirectory() as media:
            root = Path(media)
            (root / "a.txt").write_bytes(b"aaa")
            manifest = self._build([("a.txt", 3)], root)
            summary = package.summary(manifest)
            self.assertEqual(summary["database"], "erp_v3")
            self.assertEqual(summary["company_id"], 7)
            self.assertEqual(summary["app_version"], "1.2.3")


class PgFailureTests(SimpleTestCase):
    def test_raw_detail_not_shown_to_admin(self):
        message = services._pg_failure("pg_dump: error: connection to /srv/secret/path failed", what="فشل إنشاء النسخة")
        self.assertNotIn("/srv/secret/path", message)
        self.assertIn("سجل الخادم", message)


class MaintenanceGateTests(TestCase):
    def test_write_refused_while_exclusive_maintenance_held(self):
        factory = RequestFactory()
        gate = MaintenanceWriteGateMiddleware(lambda request: _ok())
        with services.maintenance_lock():
            response = gate(factory.post("/api/retail/invoices/"))
            self.assertEqual(response.status_code, 503)
            # القراءة تمر، وتأكيد الاستعادة نفسه مستثنى.
            self.assertEqual(gate(factory.get("/api/retail/invoices/")).status_code, 200)
            self.assertEqual(gate(factory.post("/api/backup/restore/confirm/")).status_code, 200)
        self.assertEqual(gate(factory.post("/api/retail/invoices/")).status_code, 200)


def _ok():
    from django.http import HttpResponse

    return HttpResponse("ok")


class DeleteCompanionsTests(TestCase):
    def test_sha256_companion_deleted_with_run(self):
        company = create_company_with_setup(name=unique_company_name())
        with tempfile.TemporaryDirectory() as tmp, override_settings(BACKUP_DIR=tmp):
            primary = Path(tmp) / "older.dump"
            primary.write_bytes(b"x")
            companion = services.backup_checksum_path(primary)
            companion.write_text("abc", encoding="utf-8")
            older = BackupRun.objects.create(company=company, filename="older.dump", status=BackupRun.STATUS_OK)
            BackupRun.objects.create(company=company, filename="newer.dump", status=BackupRun.STATUS_OK)
            services.delete_backup_run(older)
            self.assertFalse(primary.exists())
            self.assertFalse(companion.exists())


class CompanyBackupRetentionTests(TestCase):
    def test_prune_keeps_newest_and_delete_protects_last(self):
        company = create_company_with_setup(name=unique_company_name())
        with tempfile.TemporaryDirectory() as tmp, override_settings(BACKUP_DIR=tmp):
            records = []
            for index in range(3):
                record = CompanyBackup.objects.create(
                    company=company, filename=f"co-{index}.zip.enc", status=CompanyBackup.STATUS_OK
                )
                folder = services.company_backup_root(company)
                (folder / record.filename).write_bytes(b"x")
                records.append(record)
            deleted = services.prune_company_backups(company, keep=2)
            self.assertEqual(deleted, 1)
            self.assertEqual(CompanyBackup.objects.filter(company=company).count(), 2)
            services.delete_company_backup(records[2])
            with self.assertRaisesMessage(services.BackupError, "آخر نسخة شركة"):
                services.delete_company_backup(records[1])

    def test_create_uses_random_suffix(self):
        company = create_company_with_setup(name=unique_company_name())
        with tempfile.TemporaryDirectory() as tmp, override_settings(BACKUP_DIR=tmp):

            def fake_export(_company, path, password=None):
                Path(path).write_bytes(b"enc")
                return {"counts": {"rows": 1, "files": 0}}

            with patch("backup.company_export.export_company", side_effect=fake_export):
                first, _ = services.create_company_backup(company)
                second, _ = services.create_company_backup(company)
            self.assertNotEqual(first.filename, second.filename)


class CancelRestoreTests(TestCase):
    def test_cancel_invalidates_token_and_deletes_staged(self):
        user = get_user_model().objects.create_superuser(username="fix2-admin", password="x")
        staged_dir = Path(tempfile.mkdtemp(prefix=services.RESTORE_STAGING_PREFIX))
        staged = staged_dir / "upload.dump"
        staged.write_bytes(b"x")
        row = RestoreRequest.objects.create(
            user=user,
            token_hash=services._hash_token("tok123"),
            filename="b.dump",
            staged_path=str(staged),
            size_bytes=1,
            sha256="a" * 64,
            database_name="erp_v3",
            expires_at=timezone.now() + timezone.timedelta(minutes=10),
        )
        result = services.cancel_restore(user, "tok123")
        self.assertTrue(result["cancelled"])
        self.assertFalse(staged_dir.exists())
        row.refresh_from_db()
        self.assertLessEqual(row.expires_at, timezone.now())


class SweepTempDbTests(TestCase):
    def test_old_restore_temp_database_swept_prev_kept(self):
        name = f"fix2_restore_sys_20200101_000000_{os.getpid():08d}"
        with services._maintenance_conn() as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{name}"')
            conn.execute(f'CREATE DATABASE "{name}"')
        result = services.sweep_backup_orphans()
        self.assertGreaterEqual(result["temp_dbs"], 1)
        with services._maintenance_conn() as conn:
            rows = conn.execute("SELECT 1 FROM pg_database WHERE datname=%s", (name,)).fetchall()
        self.assertEqual(rows, [])


class BackupBeforeMigrateTests(TestCase):
    def test_no_pending_migrations_skips_backup(self):
        # قاعدة الاختبار مرحّلة بالكامل: لا نسخة ولا خطأ.
        call_command("backup_before_migrate")


class UpgradeAtomicCopyTests(SimpleTestCase):
    def _load(self):
        path = Path(__file__).resolve().parents[2] / "tools" / "owner-toolkit" / "py" / "erp_upgrade.py"
        spec = importlib.util.spec_from_file_location("erp_upgrade_fix2", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_copy_is_atomic_and_snapshot_lists_secrets(self):
        module = self._load()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            install = root / "install"
            (install / "backend").mkdir(parents=True)
            (install / "backend" / "manage.py").write_text("# x", encoding="utf-8")
            (install / ".env").write_text("SECRET=1", encoding="utf-8")
            (install / ".env.local").write_text("LOCAL=2", encoding="utf-8")
            result = module.snapshot(install, root / "versions", keep=3)
            self.assertEqual(sorted(result["meta"]["secret_files"]), [".env", ".env.local"])
            copied = Path(result["snapshot"]) / "install" / ".env.local"
            self.assertEqual(copied.read_text(encoding="utf-8"), "LOCAL=2")
            leftovers = list(Path(result["snapshot"]).rglob("*.upgrade-tmp-*"))
            self.assertEqual(leftovers, [])


class SweepPlainOrphanTests(TestCase):
    def test_restore_plain_dir_swept_after_one_hour_fresh_kept(self):
        import os
        import time

        old = Path(tempfile.mkdtemp(prefix="erp-v3-restore-plain-"))
        fresh = Path(tempfile.mkdtemp(prefix="erp-v3-restore-plain-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(fresh, ignore_errors=True))
        (old / "payload.bin").write_bytes(b"plain-secret")
        stale = time.time() - 2 * 3600
        os.utime(old, (stale, stale))
        result = services.sweep_backup_orphans()
        self.assertGreaterEqual(result["plain_dirs"], 1)
        self.assertFalse(old.exists())
        self.assertTrue(fresh.exists())


class RestoreOrphanMediaTests(SimpleTestCase):
    def test_orphan_media_counted_not_deleted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bundle_dir = root / "bundle"
            media_src = bundle_dir / package.MEDIA_DIR
            media_src.mkdir(parents=True)
            (media_src / "a.txt").write_bytes(b"aaa")
            import hashlib

            manifest = {
                "parts": {
                    "media": {
                        "included": True,
                        "items": [["a.txt", 3, hashlib.sha256(b"aaa").hexdigest()]],
                    }
                }
            }
            target = root / "media"
            target.mkdir()
            (target / "orphan.txt").write_bytes(b"12345")
            bundle = services.BackupBundle(bundle_dir, manifest)
            info = services.restore_bundle_media(bundle, target=target)
            self.assertEqual(info["orphan_files"], 1)
            self.assertEqual(info["orphan_bytes"], 5)
            self.assertEqual(info["orphan_sample"], ["orphan.txt"])
            self.assertTrue((target / "orphan.txt").exists())
            self.assertTrue((target / "a.txt").exists())
