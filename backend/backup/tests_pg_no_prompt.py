"""أدوات PostgreSQL لا تنتظر مدخلًا تفاعليًا ولا تعلّق النسخة.

كان `pg_dump` يُشغَّل بلا `stdin=DEVNULL`: إن غابت كلمة سر القاعدة من
الإعدادات سأل تفاعليًا، فتعلّقت العملية حتى المهلة (ساعة) وبقي ملف
النسخة صفرًا بلا رسالة. هنا يُثبت أن كل نداء يغلق المدخل، وأن رسالة
الرفض تسمّي سبب كلمة السر بدل خطأ غامض.
"""

import shutil
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from backup import services
import os

DEFAULTS = {
    "DATABASES": {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": "erp",
            "USER": "erp",
            "PASSWORD": "secret",
            "HOST": "localhost",
            "PORT": "5432",
        }
    }
}


def _tmp_path(name):
    """مسار فريد لكل عملية اختبار: التشغيل المتوازي لا يتصادم على نفس ملف."""
    folder = Path(tempfile.gettempdir()) / f"erp-tests-{os.getpid()}"
    folder.mkdir(parents=True, exist_ok=True)
    return str(folder / name)


class _Result:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


@override_settings(**DEFAULTS)
class PgToolsDoNotPromptTests(SimpleTestCase):
    def test_dump_runs_without_stdin(self):
        with (
            patch.object(services, "assert_pg_versions_compatible", return_value=("", "")),
            patch.object(services, "_pg_tool", return_value="/usr/bin/pg_dump"),
            patch.object(services.subprocess, "run", return_value=_Result()) as run,
        ):
            services.run_pg_dump(_tmp_path("does-not-need-to-exist.dump"))
        _args, kwargs = run.call_args
        self.assertIs(kwargs["stdin"], subprocess.DEVNULL)
        self.assertIn("PGCONNECT_TIMEOUT", kwargs["env"])

    def test_restore_listing_runs_without_stdin(self):
        # ملف يبدأ ببصمة pg_dump حتى يصل الفحص إلى pg_restore -l فعلًا.
        dump = Path(tempfile.mkdtemp(prefix="erp-v3-pgtest-")) / "x.dump"
        dump.write_bytes(b"PGDMP" + b"0" * 64)
        self.addCleanup(shutil.rmtree, dump.parent, True)
        with (
            patch.object(services, "_pg_tool", return_value="/usr/bin/pg_restore"),
            patch.object(services.subprocess, "run", return_value=_Result(returncode=1, stderr="boom")) as run,
            override_settings(BACKUP_ALLOW_UNENCRYPTED_RESTORE=True),
        ):
            ok, _reason = services.validate_backup(dump)
        self.assertFalse(ok)
        _args, kwargs = run.call_args
        self.assertIs(kwargs["stdin"], subprocess.DEVNULL)

    def test_failure_message_points_to_credentials_without_english_matching(self):
        # لا مطابقة لنص إنجليزي: أي رسالة من الأداة تُعرض كما هي ومعها
        # تلميح ثابت عن بيانات الاتصال.
        with (
            patch.object(services, "assert_pg_versions_compatible", return_value=("", "")),
            patch.object(services, "_pg_tool", return_value="/usr/bin/pg_dump"),
            patch.object(
                services.subprocess,
                "run",
                return_value=_Result(returncode=1, stderr="pg_dump: error: something in another language"),
            ),
        ):
            with self.assertRaises(services.BackupError) as ctx:
                services.run_pg_dump(_tmp_path("does-not-need-to-exist.dump"))
        message = str(ctx.exception)
        # بند ٣٥: التفصيل الخام للأداة يبقى في سجل السيرفر وحده (قد يحمل
        # مسار خادم داخليًا أو اسم مستخدم القاعدة)، والرسالة عربية ثابتة
        # تذكر بيانات الاتصال. التست كان يطلب النص الخام في الرسالة، وهو
        # ما رفضه بند ٣٥ — ويبقى مقصوده محفوظًا: لا مطابقة لنص إنجليزي.
        self.assertNotIn("something in another language", message)
        self.assertIn("DATABASE_URL", message)

    def test_dump_and_restore_never_prompt_for_password(self):
        with (
            patch.object(services, "assert_pg_versions_compatible", return_value=("", "")),
            patch.object(services, "_pg_tool", return_value="/usr/bin/pg_dump"),
            patch.object(services.subprocess, "run", return_value=_Result()) as run,
        ):
            services.run_pg_dump(_tmp_path("does-not-need-to-exist.dump"))
        self.assertIn("-w", run.call_args[0][0])

    def test_timeout_message_is_clear(self):
        with (
            patch.object(services, "assert_pg_versions_compatible", return_value=("", "")),
            patch.object(services, "_pg_tool", return_value="/usr/bin/pg_dump"),
            patch.object(
                services.subprocess,
                "run",
                side_effect=subprocess.TimeoutExpired(cmd="pg_dump", timeout=3600),
            ),
        ):
            with self.assertRaises(services.BackupError) as ctx:
                services.run_pg_dump(_tmp_path("does-not-need-to-exist.dump"))
        self.assertIn("مهلة", str(ctx.exception))

    def test_pg_env_defaults_connect_timeout(self):
        with patch.dict("os.environ", {}, clear=True):
            env = services._pg_env()
        self.assertEqual(env["PGCONNECT_TIMEOUT"], "15")

    def test_pg_env_overrides_inherited_timeout(self):
        # قيمة موروثة كبيرة في بيئة السيرفر كانت تُلغي المهلة القصيرة.
        with patch.dict("os.environ", {"PGCONNECT_TIMEOUT": "600"}, clear=True):
            env = services._pg_env()
        self.assertEqual(env["PGCONNECT_TIMEOUT"], "15")
