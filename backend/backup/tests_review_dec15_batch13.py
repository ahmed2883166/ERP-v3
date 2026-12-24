"""مراجعة 15/12/2026 — الدفعة 13 (النسخ الاحتياطي): تقليم لا يمسّ نسخة
شركة أخرى بلا وسم، واستعادة نسخة أقدم تُكمل ترحيلاتها أو تُرفض صراحة.
"""

import os
import tempfile
import uuid
from pathlib import Path
from unittest import mock

from django.test import TestCase, override_settings

from backup import services


def _touch(directory, name, mtime):
    path = Path(directory) / name
    path.write_bytes(b"x")
    os.utime(path, (mtime, mtime))
    return path


@override_settings(BACKUP_RETENTION_DAYS=0)  # اختبار تقليم بالعدد لا بالعمر
def _tmp_path(name):
    """مسار فريد لكل عملية اختبار: التشغيل المتوازي لا يتصادم على نفس ملف."""
    folder = Path(tempfile.gettempdir()) / f"erp-tests-{os.getpid()}"
    folder.mkdir(parents=True, exist_ok=True)
    return str(folder / name)


class PruneUnlabeledBackupsTests(TestCase):
    """D7: تقليم شركة لا يحذف ملف نسخة بلا وسم قد يكون لشركة أخرى."""

    def test_unlabeled_old_backup_survives_company_prune(self):
        prefix = services.SCHEDULED_BACKUP_PREFIX
        with tempfile.TemporaryDirectory() as work:
            base = 1_700_000_000
            # ملف قديم بلا وسم شركة (من إصدار سابق) — أقدم ملف في المجلد.
            unlabeled = _touch(work, f"{prefix}20260101_010101_000000-deadbeef.dump", base)
            # ٨ نسخ موسومة للشركة 7، الأحدث أولًا بحسب وقت التعديل.
            tagged = [
                _touch(work, f"{prefix}c7-2026010{index + 1}_010101_000000-abc{index}.dump", base + 100 + index)
                for index in range(8)
            ]

            services._prune_dir(work, prefix, 7, company=7)

            self.assertTrue(unlabeled.exists(), "تقليم شركة حذف نسخة بلا وسم قد تكون لشركة أخرى")
            # الاحتفاظ بآخر ٧ للشركة نفسها ما زال يعمل.
            remaining = sorted(p.name for p in Path(work).glob(f"{prefix}*.dump"))
            self.assertEqual(len(remaining), 8)  # 7 موسومة + غير الموسومة
            self.assertFalse(tagged[0].exists())
            self.assertTrue(tagged[-1].exists())

    def test_tagged_backup_of_other_company_is_never_pruned(self):
        prefix = services.SCHEDULED_BACKUP_PREFIX
        with tempfile.TemporaryDirectory() as work:
            base = 1_700_000_000
            other = _touch(work, f"{prefix}c9-20260101_010101_000000-aaaa1111.dump", base)
            for index in range(8):
                _touch(work, f"{prefix}c7-2026010{index + 1}_010101_000000-bbb{index}.dump", base + 100 + index)
            services._prune_dir(work, prefix, 7, company=7)
            self.assertTrue(other.exists())


class RestoreSchemaTests(TestCase):
    """D12: استعادة نسخة أقدم لا تترك مخططًا أقدم من الكود."""

    def setUp(self):
        self.temp_db = f"test_restore_b13_{uuid.uuid4().hex[:8]}"
        services._create_database(self.temp_db)
        self.addCleanup(services._drop_database_quiet, self.temp_db)

    def _install_migrations_table(self, rows=()):
        with services._maintenance_conn(self.temp_db) as conn:
            conn.execute(
                "CREATE TABLE django_migrations (id serial PRIMARY KEY, app varchar(255), "
                "name varchar(255), applied timestamptz NOT NULL DEFAULT now())"
            )
            for app, name in rows:
                conn.execute("INSERT INTO django_migrations (app, name) VALUES (%s, %s)", (app, name))

    def test_current_database_has_no_gap(self):
        missing, unknown = services.migration_gap(services.db_settings()["NAME"])
        self.assertEqual(missing, [])
        self.assertEqual(unknown, [])

    def test_empty_database_reports_every_migration_missing(self):
        self._install_migrations_table()
        missing, unknown = services.migration_gap(self.temp_db)
        self.assertEqual(unknown, [])
        self.assertGreater(len(missing), 50)

    def test_older_backup_gets_migrations_applied(self):
        self._install_migrations_table()
        with mock.patch.object(services, "migrate_database") as migrate:
            services.ensure_schema_current(self.temp_db)
        migrate.assert_called_once_with(self.temp_db)

    def test_backup_from_newer_version_is_refused(self):
        self._install_migrations_table([("core", "9999_from_the_future")])
        with mock.patch.object(services, "migrate_database") as migrate:
            with self.assertRaises(services.BackupError) as ctx:
                services.ensure_schema_current(self.temp_db)
        self.assertIn("أحدث", str(ctx.exception))
        migrate.assert_not_called()

    def test_restore_runs_the_schema_step_before_swap(self):
        """الخطوة تُستدعى داخل _restore_plain_to_database بعد التحقق."""
        with (
            mock.patch.object(services, "validate_backup", return_value=(True, "")),
            mock.patch.object(services, "ensure_schema_current") as ensure,
            mock.patch.object(services, "verify_database"),
            mock.patch.object(services, "_drop_database_quiet"),
            mock.patch.object(services, "_create_database"),
            mock.patch.object(
                services,
                "db_settings",
                return_value={"NAME": "x", "USER": "u", "PASSWORD": "", "HOST": "h", "PORT": "5432"},
            ),
            mock.patch.object(services, "_pg_tool", return_value="/bin/true"),
            mock.patch.object(services.subprocess, "run", return_value=mock.Mock(returncode=0, stderr="")),
        ):
            services._restore_plain_to_database(Path(_tmp_path("whatever.dump")), self.temp_db)
        ensure.assert_called_once_with(self.temp_db)
