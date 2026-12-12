"""قراءة `.env` من settings: الملف يُقرأ تلقائيًا، والبيئة لها الأولوية."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase

from erp_v3 import settings as project_settings


class EnvFileLoaderTests(SimpleTestCase):
    def _write(self, directory, content):
        path = Path(directory) / ".env"
        path.write_text(content, encoding="utf-8")
        return path

    def test_missing_file_changes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "absent.env"
            with mock.patch.dict(os.environ, {}, clear=True):
                project_settings._load_env_file(path)
                self.assertEqual(os.environ, {})

    def test_values_are_loaded(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write(
                tmp,
                "# تعليق\n"
                "ERP_TEST_PLAIN=value\n"
                'ERP_TEST_QUOTED="a b # c"\n'
                "ERP_TEST_INLINE=kept # هذا تعليق\n"
                "export ERP_TEST_EXPORTED=exported\n"
                "سطر بلا علامة يساوي\n"
                "\n",
            )
            with mock.patch.dict(os.environ, {}, clear=True):
                project_settings._load_env_file(path)
                self.assertEqual(os.environ["ERP_TEST_PLAIN"], "value")
                self.assertEqual(os.environ["ERP_TEST_QUOTED"], "a b # c")
                self.assertEqual(os.environ["ERP_TEST_INLINE"], "kept")
                self.assertEqual(os.environ["ERP_TEST_EXPORTED"], "exported")
                self.assertEqual(len(os.environ), 4)

    def test_environment_wins_over_the_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write(tmp, "ERP_TEST_PRIORITY=from-file\nERP_TEST_ONLY_FILE=file\n")
            with mock.patch.dict(os.environ, {"ERP_TEST_PRIORITY": "from-env"}, clear=True):
                project_settings._load_env_file(path)
                self.assertEqual(os.environ["ERP_TEST_PRIORITY"], "from-env")
                self.assertEqual(os.environ["ERP_TEST_ONLY_FILE"], "file")

    def test_settings_load_the_env_file_at_import(self):
        """نهاية لنهاية: عملية جديدة تقرأ .env فتحصل على قيمه."""
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write(
                tmp,
                "DATABASE_URL=postgres://envuser:envpass@localhost:5433/envdb\n"
                "SECRET_KEY=env-file-secret-0123456789abcdefghijklmnop\n"
                "DEBUG=true\n",
            )
            env = {
                key: value
                for key, value in os.environ.items()
                if key not in {"DATABASE_URL", "SECRET_KEY", "DEBUG", "ENV_FILE"}
            }
            env["ENV_FILE"] = str(path)
            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "import erp_v3.settings as s; "
                    "print(s.DEBUG, s.SECRET_KEY, s.DATABASES['default']['NAME'], s.DATABASES['default']['PORT'])",
                ],
                cwd=str(Path(project_settings.BASE_DIR)),
                env=env,
                capture_output=True,
                text=True,
                timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr[-800:])
            self.assertEqual(
                result.stdout.strip(),
                "True env-file-secret-0123456789abcdefghijklmnop envdb 5433",
            )

    def test_environment_beats_the_file_in_a_fresh_process(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write(
                tmp, "DATABASE_URL=postgres://file:file@localhost:5433/filedb\nSECRET_KEY=x\nDEBUG=true\n"
            )
            env = {
                key: value
                for key, value in os.environ.items()
                if key not in {"DATABASE_URL", "SECRET_KEY", "DEBUG", "ENV_FILE"}
            }
            env["ENV_FILE"] = str(path)
            env["DATABASE_URL"] = "postgres://env:env@localhost:5433/envdb"
            env["SECRET_KEY"] = "environment-secret-0123456789abcdefghijkl"
            result = subprocess.run(
                [sys.executable, "-c", "import erp_v3.settings as s; print(s.DATABASES['default']['NAME'])"],
                cwd=str(Path(project_settings.BASE_DIR)),
                env=env,
                capture_output=True,
                text=True,
                timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr[-800:])
            self.assertEqual(result.stdout.strip(), "envdb")
