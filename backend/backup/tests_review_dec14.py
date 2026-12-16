"""مراجعة 14/12/2026 — رابط تنزيل النسخ التلقائية.

الثغرة: الخادم كان يبني download_url بـ«/api/backup/auto/...» والواجهة
تضيف «/api» بنفسها (apiDownload)، فيصير «/api/api/backup/...» و404
صامت عند تحميل النسخة التلقائية أو نسخة ما قبل التصفير. المسار الآن
نسبي لجذر الـAPI كما في بقية نقاط التنزيل.
"""

import tempfile
from pathlib import Path

from django.test import TestCase, override_settings

from backup.services import AUTO_BACKUP_PREFIX, list_auto_backups


class AutoBackupDownloadUrlTests(TestCase):
    def test_download_url_is_relative_to_api_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            # اسم موسوم بشركة: الملفات غير الموسومة لمدير النظام وحده (بند 4/8).
            name = f"{AUTO_BACKUP_PREFIX}c1-20261214_120000_000000-abcdef01.dump"
            Path(tmp, name).write_bytes(b"PGDMP-fake")
            with override_settings(BACKUP_DIR=tmp):
                rows = list_auto_backups()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["filename"], name)
            self.assertEqual(rows[0]["download_url"], f"/backup/auto/{name}/")
            self.assertFalse(rows[0]["download_url"].startswith("/api/"))
