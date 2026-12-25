"""اختبارات النسخ الاحتياطي والاستعادة والتصفير.

القاعدة: الاستعادة والتصفير لا تعملان أبدًا على قاعدة اختبار من الواجهة
(حارس)، لذلك تُختبر آليتهما على مستوى الخدمة مباشرة، وتُختبر الواجهة
على رفضها في بيئة الاختبار وعلى رفض غير المدير.
"""

import base64
import datetime
import tempfile
from datetime import time as dtime
from pathlib import Path
from unittest.mock import patch

import psycopg
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from backup import crypto, services
from backup.models import BackupRun, BackupSchedule, ResetRequest
from backup.services import (
    BackupError,
    backup_dir,
    confirm_reset,
    db_settings,
    perform_wipe,
    request_reset,
    restore_to_database,
    run_pg_dump,
    run_scheduled_backup,
    validate_backup,
)
from core.models import Company, User
from permissions.services import assign_role, seed_default_roles
from retail.models import Product
from retail.tests import make_company

# كلمة سر المدير في هذه الاختبارات — تُضبط صراحةً في setUp حتى لا تعتمد
# على كلمة السر الداخلية لدالة make_company المساعِدة.
ADMIN_PASSWORD = "ResetPass123"
SCRATCH_DB = "erp_v3_restore_check"


def _scratch_conn(dbname):
    s = db_settings()
    return psycopg.connect(
        dbname=dbname,
        user=s["USER"],
        password=s["PASSWORD"],
        host=s["HOST"],
        port=int(s["PORT"]),
        autocommit=True,
    )


def _drop_scratch():
    try:
        with _scratch_conn("postgres") as conn:
            conn.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid()",
                (SCRATCH_DB,),
            )
            conn.execute('DROP DATABASE IF EXISTS "%s"' % SCRATCH_DB)
    except Exception:
        pass


class BackupKeyBootstrapTests(SimpleTestCase):
    """مفتاح النسخ الاحتياطي: رسالة واضحة + توليد تطوير معزول.

    التوليد التلقائي يكتب في .env الحقيقي، فالاختبار يعمل على مجلد مؤقت
    (BASE_DIR) ولا يلمس ملف المستخدم ولا يترك أثرًا بعد انتهائه.
    """

    def _env_path(self, tmpdir):
        return Path(tmpdir) / ".env"

    @override_settings(DEBUG=True, TESTING=False, BACKUP_ENCRYPTION_KEY="", BACKUP_ENCRYPTION_KEY_FILE="")
    def test_debug_generates_key_and_writes_env_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            with override_settings(BASE_DIR=tmpdir):
                current, keys = crypto.load_keys()
            content = self._env_path(tmpdir).read_text(encoding="utf-8")
        self.assertEqual(len(current), 32)
        self.assertIn(current, keys)
        self.assertIn("BACKUP_ENCRYPTION_KEY=", content)
        self.assertIn(base64.b64encode(current).decode(), content)

    @override_settings(DEBUG=True, TESTING=False, BACKUP_ENCRYPTION_KEY="", BACKUP_ENCRYPTION_KEY_FILE="")
    def test_second_run_reuses_key_written_to_env(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            env_path = self._env_path(tmpdir)
            env_path.write_text("SECRET_KEY=keep-me\n", encoding="utf-8")
            with override_settings(BASE_DIR=tmpdir):
                first, _ = crypto.load_keys()
                second, _ = crypto.load_keys()
            content = env_path.read_text(encoding="utf-8")
        # لا يكتب المفتاح مرتين ولا يمسّ بقية الملف، والنداء الثاني يعيد
        # المفتاح نفسه (وإلا صارت نسخ العملية نفسها غير قابلة للفك معًا).
        self.assertEqual(content.count("BACKUP_ENCRYPTION_KEY="), 1)
        self.assertIn("SECRET_KEY=keep-me", content)
        self.assertEqual(len(first), 32)
        self.assertEqual(first, second)

    @override_settings(DEBUG=False, TESTING=False, BACKUP_ENCRYPTION_KEY="", BACKUP_ENCRYPTION_KEY_FILE="")
    def test_production_refuses_without_generating(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            with override_settings(BASE_DIR=tmpdir):
                with self.assertRaises(crypto.BackupCryptoError) as ctx:
                    crypto.load_keys()
            written = self._env_path(tmpdir).exists()
        message = str(ctx.exception)
        self.assertIn(crypto.GENERATE_KEY_COMMAND, message)
        self.assertFalse(written, "الإنتاج لا يولّد مفتاحًا صامتًا ولا يكتب .env.")

    @override_settings(DEBUG=True, TESTING=False, BACKUP_ENCRYPTION_KEY="not-base64!!", BACKUP_ENCRYPTION_KEY_FILE="")
    def test_invalid_key_message_names_the_command(self):
        with self.assertRaises(crypto.BackupCryptoError) as ctx:
            crypto.load_keys()
        message = str(ctx.exception)
        self.assertIn("base64", message)
        self.assertIn(crypto.GENERATE_KEY_COMMAND, message)

    @override_settings(DEBUG=True, TESTING=False, BACKUP_ENCRYPTION_KEY="c2hvcnQ=", BACKUP_ENCRYPTION_KEY_FILE="")
    def test_wrong_length_message_states_the_length(self):
        # "short" = 5 بايت بعد فك base64 — الرسالة تقول الطول الحالي والمطلوب.
        with self.assertRaises(crypto.BackupCryptoError) as ctx:
            crypto.load_keys()
        message = str(ctx.exception)
        self.assertIn("32", message)
        self.assertIn("5", message)
        self.assertIn(crypto.GENERATE_KEY_COMMAND, message)


class BackupTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.user.set_password(ADMIN_PASSWORD)
        self.user.save(update_fields=["password"])
        roles = seed_default_roles(self.company)
        self.viewer = User.objects.create_user(
            username="viewer",
            password="viewer123",
            role=User.Role.VIEWER,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.viewer, roles["viewer"], self.company, self.branch)
        self.product = Product.objects.create(
            company=self.company,
            name="صنف أ",
            sku="A1",
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def tearDown(self):
        _drop_scratch()

    # -- حالة التحميل والصلاحيات -------------------------------------------

    def test_status_admin_ok_viewer_limited(self):
        resp = self.client.get("/api/backup/status/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["database"], db_settings()["NAME"])
        self.assertTrue(resp.data["pg_tools"]["pg_dump"])
        # «مشاهدة فقط» لا يرى شاشة النسخ أصلًا (قرار 16/12): backup:view
        # صلاحية صريحة لا تأتي مع صلاحيات العرض العامة.
        self.client.force_authenticate(user=self.viewer)
        resp = self.client.get("/api/backup/status/")
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_download_is_real_pg_dump(self):
        # نسخة القاعدة كاملة (كل الشركات): المشرف العام وحده — تغيير مقصود
        # في دفعة 2، واختبارات backup.tests_system_admin تحدّثت معه.
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])
        resp = self.client.get("/api/backup/download/")
        self.assertEqual(resp.status_code, 200)
        body = b"".join(resp.streaming_content)
        # مشفر: لا يبدأ ببصمة pg_dump، وبعد فك التشفير حزمة كاملة فيها
        # ملف pg_dump حقيقي (قاعدة البيانات) ومعه المرفقات والمفاتيح.
        self.assertFalse(body.startswith(b"PGDMP"), body[:20])
        self.assertTrue(body.startswith(crypto.MAGIC), body[:20])
        enc = Path(tempfile.gettempdir()) / "erp-v3-test-download.dump"
        try:
            enc.write_bytes(body)
            with services.plain_backup(enc) as payload:
                self.assertTrue(payload[0].read_bytes().startswith(b"PGDMP"))
                self.assertIsNotNone(payload.bundle)
        finally:
            enc.unlink(missing_ok=True)
        self.assertIn(".dump", resp["Content-Disposition"])

    def test_auto_download_forbidden_for_non_admin(self):
        data = request_reset(self.user)
        filename = data["backup"]["filename"]
        try:
            self.client.force_authenticate(user=self.viewer)
            resp = self.client.get(f"/api/backup/auto/{filename}/")
            self.assertEqual(resp.status_code, 403, resp.content)
        finally:
            (backup_dir() / filename).unlink(missing_ok=True)

    def test_download_forbidden_for_non_admin(self):
        self.client.force_authenticate(user=self.viewer)
        resp = self.client.get("/api/backup/download/")
        self.assertEqual(resp.status_code, 403, resp.content)

    # -- التحقق من ملف النسخة ----------------------------------------------

    def _make_dump(self):
        tmp = Path(tempfile.gettempdir()) / "erp-v3-test-backup.dump"
        run_pg_dump(tmp)
        self.addCleanup(lambda: tmp.unlink(missing_ok=True))
        return tmp

    @override_settings(BACKUP_ALLOW_UNENCRYPTED_RESTORE=True)
    def test_validate_backup_accepts_own_dump(self):
        # tests the restore path, not the encryption policy
        tmp = self._make_dump()
        ok, reason = validate_backup(tmp)
        self.assertTrue(ok, reason)

    def test_validate_backup_rejects_garbage_and_empty(self):
        garbage = Path(tempfile.gettempdir()) / "erp-v3-garbage.dump"
        garbage.write_bytes(b"not a backup at all")
        self.addCleanup(lambda: garbage.unlink(missing_ok=True))
        ok, reason = validate_backup(garbage)
        self.assertFalse(ok)
        self.assertIn("pg_dump", reason)
        empty = Path(tempfile.gettempdir()) / "erp-v3-empty.dump"
        empty.write_bytes(b"")
        self.addCleanup(lambda: empty.unlink(missing_ok=True))
        ok, _ = validate_backup(empty)
        self.assertFalse(ok)

    def test_validate_backup_rejects_plain_sql_dump(self):
        plain = Path(tempfile.gettempdir()) / "erp-v3-plain.dump"
        plain.write_text("-- plain SQL dump\nSELECT 1;\n")
        self.addCleanup(lambda: plain.unlink(missing_ok=True))
        ok, _ = validate_backup(plain)
        self.assertFalse(ok)

    def test_restore_to_scratch_refuses_bad_file(self):
        garbage = Path(tempfile.gettempdir()) / "erp-v3-garbage2.dump"
        garbage.write_bytes(b"garbage")
        self.addCleanup(lambda: garbage.unlink(missing_ok=True))
        with self.assertRaises(BackupError):
            restore_to_database(garbage, SCRATCH_DB)
        # القاعدة المؤقتة لا تبقى بعد الفشل.
        with _scratch_conn("postgres") as conn:
            exists = conn.execute(
                "SELECT count(*) FROM pg_database WHERE datname = %s",
                (SCRATCH_DB,),
            ).fetchone()[0]
        self.assertEqual(exists, 0)

    def test_restore_endpoint_refuses_in_tests(self):
        # الاستعادة تحتاج مشرفًا عامًا أولًا (SM-03)، ثم يرفضها حارس قاعدة الاختبار.
        root = User.objects.create_superuser(username="root-restore-guard", password="pass1234")
        self.client.force_authenticate(user=root)
        tmp = self._make_dump()
        with open(tmp, "rb") as f:
            resp = self.client.post(
                "/api/backup/restore/",
                {"file": f},
                format="multipart",
            )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("الاختبارات", resp.data["detail"])

    def test_restore_endpoint_refuses_non_admin(self):
        self.client.force_authenticate(user=self.viewer)
        resp = self.client.post(
            "/api/backup/restore/",
            {"file": b"garbage"},
            format="multipart",
        )
        self.assertEqual(resp.status_code, 403, resp.content)

    # -- طلب التصفير: نسخة تلقائية أولًا -----------------------------------

    def test_reset_request_creates_backup_first(self):
        data = request_reset(self.user)
        self.assertIn("token", data)
        self.assertEqual(data["company_name"], self.company.name)
        backup = data["backup"]
        path = backup_dir() / backup["filename"]
        try:
            self.assertTrue(path.exists())
            self.assertFalse(path.read_bytes().startswith(b"PGDMP"))
            self.assertTrue(crypto.is_encrypted_file(path))
            self.assertEqual(path.stat().st_size, backup["size"])
            self.assertTrue(
                ResetRequest.objects.filter(
                    user=self.user,
                    company_name=self.company.name,
                ).exists()
            )
        finally:
            path.unlink(missing_ok=True)

    # -- تأكيد التصفير: الرمز + كلمة السر + اسم الشركة ----------------------

    def _request(self):
        data = request_reset(self.user)
        path = backup_dir() / data["backup"]["filename"]
        self.addCleanup(lambda: path.unlink(missing_ok=True))
        return data

    def test_reset_wrong_token_refused(self):
        self._request()
        with self.assertRaises(BackupError):
            confirm_reset(self.user, "bad-token", ADMIN_PASSWORD, self.company.name)
        self.assertEqual(Company.objects.count(), 1)

    def test_reset_wrong_password_refused(self):
        data = self._request()
        with self.assertRaises(BackupError) as ctx:
            confirm_reset(
                self.user,
                data["token"],
                "wrong-password",
                self.company.name,
            )
        self.assertIn("كلمة سر", str(ctx.exception))
        self.assertEqual(Company.objects.count(), 1)

    def test_reset_wrong_company_name_refused(self):
        data = self._request()
        with self.assertRaises(BackupError):
            confirm_reset(
                self.user,
                data["token"],
                ADMIN_PASSWORD,
                "شركة أخرى",
            )
        self.assertEqual(Company.objects.count(), 1)

    def test_reset_without_request_refused(self):
        # بلا طلب رمز أصلًا — لا يوجد رمز صالح.
        with self.assertRaises(BackupError):
            confirm_reset(self.user, "no-such-token", ADMIN_PASSWORD, self.company.name)
        self.assertEqual(Company.objects.count(), 1)

    def test_reset_success_wipes_business_keeps_admin(self):
        Company.objects.create(
            name="شركة ثانية",
            currency=self.company.currency,
        )
        data = self._request()
        summary = confirm_reset(
            self.user,
            data["token"],
            ADMIN_PASSWORD,
            self.company.name,
            company_backup_acknowledged=True,
        )
        # التصفير مقيّد بشركة الطالب: الشركة الثانية لا تُمسّ.
        self.assertEqual(Company.objects.count(), 1)
        self.assertEqual(Product.objects.count(), 0)
        self.assertGreater(summary["total_deleted"], 0)
        self.assertEqual(summary["remaining"], {})
        # المدير باقٍ بحسابه، بلا شركة — يستطيع الدخول وإنشاء شركة جديدة.
        admin = User.objects.get(username="admin")
        self.assertIsNone(admin.company)
        self.assertTrue(admin.check_password(ADMIN_PASSWORD))
        # التصفير يعيد البرنامج لحالة جديدة: مستخدمو الشركة عدا من طلبه
        # يُحذفون (دفعة 2)، فلا يبقى حساب قديم يدخل بعد المسح.
        self.assertFalse(User.objects.filter(username="viewer").exists())
        # الرمز استُخدم، والنسخة التلقائية ما زالت على القرص.
        req = ResetRequest.objects.get(user=self.user)
        self.assertIsNotNone(req.used_at)
        self.assertTrue((backup_dir() / data["backup"]["filename"]).exists())

    def test_reset_endpoints_refuse_in_tests(self):
        resp = self.client.post("/api/backup/reset/request/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("الاختبارات", resp.data["detail"])
        resp = self.client.post(
            "/api/backup/reset/confirm/",
            {
                "token": "x",
                "password": "y",
                "confirmation": "z",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_reset_endpoints_refuse_non_admin(self):
        self.client.force_authenticate(user=self.viewer)
        resp = self.client.post("/api/backup/reset/request/", {}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        resp = self.client.post(
            "/api/backup/reset/confirm/",
            {
                "token": "x",
                "password": "y",
                "confirmation": "z",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)

    # -- المسح المباشر (وحدة perform_wipe) ----------------------------------

    def test_perform_wipe_keeps_system_tables(self):
        summary = perform_wipe(self.company, actor=self.user)
        self.assertEqual(Company.objects.count(), 0)
        self.assertEqual(Product.objects.count(), 0)
        self.assertTrue(User.objects.filter(username="admin").exists())
        self.assertGreater(summary["total_deleted"], 0)


class BackupRestoreDataTests(TransactionTestCase):
    """الاستعادة في قاعدة مؤقتة — تحتاج TransactionTestCase لأن pg_dump
    (اتصال منفصل) لا يرى بيانات معاملة TestCase غير المثبَّتة."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.product = Product.objects.create(
            company=self.company,
            name="صنف أ",
            sku="A1",
        )

    def tearDown(self):
        _drop_scratch()

    # الاستعادة إلى قاعدة مسودة تختبر آلية النسخ/الاستعادة نفسها، لا سياسة
    # رفض النسخ غير المشفرة: النسخة هنا يولّدها pg_dump غير مشفرة، فنسمح بها
    # صراحة كما يفعل مسار الاستعادة القديم الموثّق.
    @override_settings(BACKUP_ALLOW_UNENCRYPTED_RESTORE=True)
    def test_restore_to_scratch_database(self):
        tmp = Path(tempfile.gettempdir()) / "erp-v3-test-backup.dump"
        try:
            run_pg_dump(tmp)
            restore_to_database(tmp, SCRATCH_DB)
            with _scratch_conn(SCRATCH_DB) as conn:
                companies = conn.execute("SELECT count(*) FROM core_company").fetchone()[0]
                self.assertEqual(companies, 1)
                name = conn.execute("SELECT name FROM core_company").fetchone()[0]
                self.assertEqual(name, self.company.name)
                products = conn.execute("SELECT count(*) FROM retail_product").fetchone()[0]
                self.assertEqual(products, 1)
        finally:
            tmp.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# النسخ الاحتياطي المجدول (حزمة C — البند 9).
# ---------------------------------------------------------------------------


@override_settings(BACKUP_RETRY_DELAY_SECONDS=0)
class ScheduledBackupTests(TestCase):
    # بلا فاصل إعادة بين محاولات pg_dump في الاختبار (الافتراضي 60 ثانية).
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def _due_schedule(self, **kw):
        defaults = dict(
            company=self.company,
            frequency=BackupSchedule.FREQUENCY_DAILY,
            time_of_day=dtime(0, 0),
            keep_n=3,
            is_active=True,
        )
        defaults.update(kw)
        return BackupSchedule.objects.create(**defaults)

    def test_due_schedule_runs_and_logs_ok(self):
        """جدول مستحق → تشغيل ناجح مسجَّل OK مع ملف على القرص."""
        schedule = self._due_schedule()
        with patch("backup.services.run_pg_dump") as dump:

            def _fake(path):
                Path(path).write_bytes(b"PGDMP-FAKE")

            dump.side_effect = _fake
            run = run_scheduled_backup(schedule)
        self.assertEqual(run.status, BackupRun.STATUS_OK)
        self.assertTrue(run.filename.startswith("erp-v3-scheduled-backup-"))
        # الحجم المسجَّل هو حجم الملف على القرص. النسخة المجدولة بقت حزمة
        # (manifest + قاعدة + مفاتيح + ترخيص + مرفقات)، فالحجم مش رقم ثابت:
        # بيتحقق إنه مطابق للملف وإنه أكبر من رأس التشفير + محتوى الـdump.
        saved = backup_dir() / run.filename
        self.assertTrue(crypto.is_encrypted_file(saved))
        self.assertEqual(run.size_bytes, saved.stat().st_size)
        self.assertGreater(run.size_bytes, 37 + 32 + 10 + 16)
        self.assertIsNotNone(run.finished_at)
        schedule.refresh_from_db()
        self.assertIsNotNone(schedule.last_run_at)
        # لا يُعاد تشغيله في نفس اليوم.
        self.assertFalse(schedule.is_due(timezone.now()))

    def test_failed_pg_dump_logs_failed_without_crashing(self):
        """فشل pg_dump → سجل FAILED ورسالة خطأ، ولا استثناء ينتشر."""
        schedule = self._due_schedule()
        with patch("backup.services.run_pg_dump", side_effect=BackupError("pg_dump مفقود")):
            run = run_scheduled_backup(schedule)
        self.assertEqual(run.status, BackupRun.STATUS_FAILED)
        self.assertIn("pg_dump مفقود", run.error)
        self.assertIsNotNone(run.finished_at)

    def test_command_runs_due_and_skips_not_due(self):
        """الأمر ينفّذ المستحق فقط ويتجاهل غير المستحق.

        الساعة مثبتة عند منتصف اليوم: كان الموعد «غير المستحق» يُبنى على
        23:59، وبعد منتصف الليل يكون ذلك الموعد قد حلّ فعلًا ولا نسخة بعده
        فيصير مستحقًا بالتعويض — فكان التست يقع في أي رن بعد 00:00، ويُتهم
        المجدول وهو سليم. الوقت الآن نسبي إلى ساعة مثبتة، فالحالتان ثابتتان
        في أي ساعة: 11:00 حلّ قبل الساعة المثبتة، و18:00 لم يحلّ بعد.
        """
        fixed = timezone.localtime(timezone.now()).replace(hour=12, minute=0, second=0, microsecond=0)
        with patch("django.utils.timezone.now", return_value=fixed):
            due = self._due_schedule(time_of_day=dtime(11, 0))
            not_due = self._due_schedule(time_of_day=dtime(18, 0))
            with patch("backup.services.run_pg_dump") as dump:
                dump.side_effect = lambda p: Path(p).write_bytes(b"x")
                call_command("run_scheduled_backups")
        self.assertEqual(BackupRun.objects.filter(schedule=due).count(), 1)
        self.assertEqual(BackupRun.objects.filter(schedule=not_due).count(), 0)

    def test_weekly_schedule_only_on_its_weekday(self):
        # مرجع الاستحقاق الآن الحقيقي: الجدول يُنشأ بـcreated_at الحالي،
        # فتاريخ ثابت في الماضي يجعل أقرب موعد سابقًا للإنشاء فلا يُحتسب.
        now = timezone.localtime()
        schedule = self._due_schedule(
            frequency=BackupSchedule.FREQUENCY_WEEKLY,
            weekday=now.weekday(),
            time_of_day=dtime(0, 0),
        )
        self.assertTrue(schedule.is_due(now))
        schedule.weekday = (now.weekday() + 1) % 7
        # نجاح بعد موعد الأسبوع الماضي لهذا اليوم، فلا استحقاق حتى موعده التالي.
        schedule.last_success_at = now - datetime.timedelta(days=6)
        self.assertFalse(schedule.is_due(now))

    def test_schedules_api_requires_admin_and_lists_runs(self):
        schedule = self._due_schedule()
        resp = self.client.get("/api/backup/schedules/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.json()["results"]), 1)
        self.assertEqual(resp.json()["results"][0]["id"], schedule.pk)
        resp = self.client.get("/api/backup/runs/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["results"], [])
        resp = self.client.post(
            "/api/backup/schedules/",
            {
                "frequency": "weekly",
                "time_of_day": "03:00",
                "keep_n": 5,
            },
        )
        self.assertEqual(resp.status_code, 400)  # أسبوعي بلا يوم → مرفوض


class SecondaryBackupTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.primary = Path(self.tmp.name) / "primary"
        self.secondary = Path(self.tmp.name) / "secondary"
        self.primary.mkdir()
        from django.test import override_settings

        self._override = override_settings(BACKUP_DIR=str(self.primary), BACKUP_SECONDARY_ROOT=str(self.tmp.name))
        self._override.enable()
        self.addCleanup(self._override.disable)

    def _set_secondary(self, path):
        from backup.models import BackupSettings

        BackupSettings.objects.update_or_create(company=self.company, defaults={"secondary_dir": str(path)})

    def test_scheduled_backup_copied_to_secondary_with_retention(self):
        self._set_secondary(self.secondary)
        # نسخ ثانية قديمة زائدة عن الاحتفاظ
        self.secondary.mkdir(parents=True)
        for i in range(4):
            # أسماء النسخ القديمة تحمل شركة الجدول (SM-04)، والحذف لكل شركة (SM-09).
            old = self.secondary / f"erp-v3-scheduled-backup-c{self.company.pk}-2026010{i}_000000.dump"
            old.write_bytes(b"old")
        schedule = BackupSchedule.objects.create(
            company=self.company,
            frequency=BackupSchedule.FREQUENCY_DAILY,
            time_of_day=dtime(0, 0),
            keep_n=2,
            is_active=True,
        )
        with patch("backup.services.run_pg_dump", side_effect=lambda p: Path(p).write_bytes(b"PGDMP-FAKE")):
            run = run_scheduled_backup(schedule)
        self.assertEqual(run.status, BackupRun.STATUS_OK)
        self.assertEqual(run.secondary_status, "OK")
        self.assertTrue((self.secondary / run.filename).exists())
        self.assertEqual(len(list(self.secondary.glob("erp-v3-scheduled-backup-*.dump"))), 2)

    def test_unwritable_secondary_reported_primary_kept(self):
        blocker = Path(self.tmp.name) / "blocker"
        blocker.write_bytes(b"file not dir")
        self._set_secondary(blocker / "sub")
        schedule = BackupSchedule.objects.create(
            company=self.company,
            frequency=BackupSchedule.FREQUENCY_DAILY,
            time_of_day=dtime(0, 0),
            keep_n=2,
            is_active=True,
        )
        with patch("backup.services.run_pg_dump", side_effect=lambda p: Path(p).write_bytes(b"PGDMP-FAKE")):
            run = run_scheduled_backup(schedule)
        # ١٩/م-٤: فشل الوجهة الثانية بقى يظهر على حالة التشغيل نفسها بدل
        # ما يفضل OK — النسخة الأساسية موجودة، بس التشغيل مش ناجح بالكامل.
        # (بند ١٠٠) الحالة «جزئية» لا «فاشلة»: الأساسية سليمة، وإعادة
        # المحاولة تقع على الثانية وحدها.
        self.assertEqual(run.status, BackupRun.STATUS_PARTIAL)
        self.assertEqual(run.secondary_status, "FAILED")
        self.assertTrue(run.secondary_error)
        self.assertTrue((self.primary / run.filename).exists())

    def test_settings_endpoint_validates_and_warns_same_drive(self):
        resp = self.client.put("/api/backup/settings/", {"secondary_dir": str(self.secondary)}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["secondary_dir"], str(self.secondary))
        blocker = Path(self.tmp.name) / "blocker2"
        blocker.write_bytes(b"x")
        resp = self.client.put("/api/backup/settings/", {"secondary_dir": str(blocker / "sub")}, format="json")
        self.assertEqual(resp.status_code, 400)
        from backup.services import secondary_drive_warning

        self.assertIsNotNone(secondary_drive_warning("C:\\ERP-v3-Backups"))
        self.assertIsNone(secondary_drive_warning("D:\\ERP-v3-Backups"))
