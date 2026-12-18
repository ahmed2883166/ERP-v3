"""أمر `backup_now`: نسخة كاملة قبل أي ترحيل، وفشله يوقف الترحيل.

الملف التشغيلي (tools/owner-toolkit/lib/Admrail-Client.ps1) يأخذ نسخة قبل
`migrate` عند وجود هجرات معلّقة، ويعتمد على كود الخروج هنا: نجاح = 0، فشل = غير صفري.
"""

import json
import tempfile
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from backup.services import BackupError


class BackupNowCommandTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.override = override_settings(BACKUP_DIR=self.tmp.name)
        self.override.enable()
        self.addCleanup(self.override.disable)

    def test_writes_encrypted_full_backup(self):
        with patch("backup.services.run_pg_dump", side_effect=lambda path: Path(path).write_bytes(b"PGDMP-FAKE")):
            out = StringIO()
            call_command("backup_now", stdout=out)
        files = list(Path(self.tmp.name).glob("*.dump"))
        self.assertEqual(len(files), 1, f"متوقع ملف نسخة واحد، الموجود: {files}")
        self.assertGreater(files[0].stat().st_size, 0)
        self.assertIn(files[0].name, out.getvalue())

    def test_json_output_is_machine_readable(self):
        with patch("backup.services.run_pg_dump", side_effect=lambda path: Path(path).write_bytes(b"PGDMP-FAKE")):
            out = StringIO()
            call_command("backup_now", "--json", stdout=out)
        payload = json.loads(out.getvalue().strip().splitlines()[-1])
        self.assertIn("filename", payload)
        self.assertGreater(payload["size"], 0)

    def test_failure_raises_command_error(self):
        with patch("backup.services.run_pg_dump", side_effect=BackupError("pg_dump مفقود")):
            with self.assertRaises(CommandError):
                call_command("backup_now", stdout=StringIO())

    def test_failure_leaves_no_partial_file(self):
        with patch("backup.services.run_pg_dump", side_effect=BackupError("فشل")):
            with self.assertRaises(CommandError):
                call_command("backup_now", stdout=StringIO())
        self.assertEqual(list(Path(self.tmp.name).glob("*.dump")), [])
