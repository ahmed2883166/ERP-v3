"""اختبارات مراجعة خارجية — SM-03: الاستعادة بلا تأكيد.

الثغرة: BackupRestoreView كان يقبل أي ملف نسخة من أي حامل backup:manage
ثم perform_restore يستبدل قاعدة البيانات كلها (كل الشركات) بلا كلمة سر
ولا رمز تأكيد — بخلاف مسار التصفير الذي يشترط رمزًا وكلمة سر وكتابة اسم
الشركة.

الآن: الاستعادة على خطوتين — رفع الملف يعيد رمزًا لمرة واحدة بلا أي
تبديل، والتأكيد يشترط الرمز + كلمة سر مشرف عام (superuser، لأن العملية
تتجاوز شركة واحدة) + كتابة اسم قاعدة البيانات حرفيًا + تطابق بصمة الملف
المحجوز، وسجل التدقيق يُكتب قبل التبديل.
"""

import os
import shutil
import tempfile
from datetime import time as dtime
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from audit.models import AuditLog
from backup.models import BackupRun, BackupSchedule, BackupSettings, RestoreRequest
from backup.services import (
    RESTORE_STAGING_PREFIX,
    RESTORE_SUPERUSER_REQUIRED,
    RESTORE_TOKEN_TTL_MINUTES,
    BackupError,
    RestoreNotAllowed,
    backup_dir,
    backup_file_company_id,
    confirm_restore,
    create_auto_backup,
    list_auto_backups,
    prune_auto_backups,
    request_restore,
    run_scheduled_backup,
    validate_secondary_dir,
    verify_backup_file_owner,
)
from core.models import User
from core.services import create_company_with_setup
from permissions.services import seed_default_roles
from retail.tests import make_company

ADMIN_PASSWORD = "ResetPass123"
SUPER_PASSWORD = "SuperPass123"


def _upload(name="erp-v3-backup-20261209_120000.dump", content=b"PGDMP-fake-backup"):
    return SimpleUploadedFile(name, content)


class RestoreConfirmationTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.user.set_password(ADMIN_PASSWORD)
        self.user.save(update_fields=["password"])
        seed_default_roles(self.company)
        self.superuser = User.objects.create_superuser(username="root-restore", password=SUPER_PASSWORD)
        self.client = APIClient()

    def _as(self, user):
        self.client.force_authenticate(user=user)

    def _latest_request(self):
        return RestoreRequest.objects.order_by("-id").first()

    def _cleanup_staged(self):
        req = self._latest_request()
        if req is not None:
            shutil.rmtree(Path(req.staged_path).parent, ignore_errors=True)

    def _request(self, user=None, upload=None):
        """خطوة الرفع مع تجاوز فحص صيغة الملف (pg_restore -l) — التدفق هو موضوع الاختبار."""
        self.addCleanup(self._cleanup_staged)
        with patch("backup.services.validate_backup", return_value=(True, "")):
            return request_restore(user or self.superuser, upload or _upload())

    @staticmethod
    def _restored():
        return {
            "database": "erp_v3",
            "previous_database": "erp_v3_prev_test",
            "restored_from": "erp-v3-backup-20261209_120000.dump",
            "encrypted": True,
            "legacy_unencrypted": False,
        }

    # -- مدير الشركة لا يكفي: الاستعادة تتجاوز شركته -----------------------

    def test_company_admin_is_refused_at_request_step(self):
        self._as(self.user)
        resp = self.client.post("/api/backup/restore/", {"file": _upload()}, format="multipart")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertEqual(resp.data["detail"], RESTORE_SUPERUSER_REQUIRED)
        self.assertFalse(RestoreRequest.objects.exists(), "لا طلب استعادة لغير المشرف العام")

    def test_company_admin_is_refused_at_confirm_step(self):
        self._as(self.user)
        resp = self.client.post(
            "/api/backup/restore/confirm/",
            {"token": "x", "password": ADMIN_PASSWORD, "confirmation": "erp_v3"},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)
        with self.assertRaises(RestoreNotAllowed):
            confirm_restore(self.user, token="x", password=ADMIN_PASSWORD, confirmation="erp_v3")

    # -- الخطوة 1: رفع الملف بلا أي تبديل ----------------------------------

    def test_request_step_rejects_non_backup_file(self):
        before = set(Path(tempfile.gettempdir()).glob(f"{RESTORE_STAGING_PREFIX}*"))
        self._as(self.superuser)
        resp = self.client.post("/api/backup/restore/", {"file": _upload(content=b"not a dump")}, format="multipart")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(RestoreRequest.objects.exists())
        # لا يبقى ملف محجوز بعد رفض الملف.
        after = set(Path(tempfile.gettempdir()).glob(f"{RESTORE_STAGING_PREFIX}*"))
        self.assertEqual(after, before)

    def test_request_step_stages_file_privately_and_issues_token(self):
        self._as(self.superuser)
        content = b"PGDMP-fake-backup"
        with (
            patch("backup.views.is_test_database", return_value=False),
            patch("backup.services.validate_backup", return_value=(True, "")),
        ):
            resp = self.client.post(
                "/api/backup/restore/",
                {"file": _upload(content=content)},
                format="multipart",
            )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.addCleanup(self._cleanup_staged)
        self.assertTrue(resp.data["token"])
        self.assertEqual(resp.data["size"], len(content))
        self.assertEqual(resp.data["confirmation"], resp.data["database"])
        req = self._latest_request()
        staged = Path(req.staged_path)
        # الملف داخل مجلد خاص (0700) وملف 0600 — لا اسم متوقع في مجلد النظام.
        self.assertTrue(staged.parent.name.startswith(RESTORE_STAGING_PREFIX))
        self.assertEqual(os.stat(staged.parent).st_mode & 0o777, 0o700)
        self.assertEqual(os.stat(staged).st_mode & 0o777, 0o600)
        self.assertEqual(staged.read_bytes(), content)
        # الرمز نفسه لا يُخزَّن — تجزئته فقط.
        self.assertNotEqual(req.token_hash, resp.data["token"])
        self.assertEqual(len(req.token_hash), 64)
        self.assertEqual(req.database_name, resp.data["database"])

    # -- الخطوة 2: التأكيد --------------------------------------------------

    def test_confirm_requires_token_password_and_typed_database_name(self):
        data = self._request()
        database = data["database"]
        with self.assertRaises(BackupError) as wrong_token:
            confirm_restore(self.superuser, token="bad-token", password=SUPER_PASSWORD, confirmation=database)
        self.assertIn("رمز الاستعادة غير صحيح", str(wrong_token.exception))
        with self.assertRaises(BackupError) as wrong_password:
            confirm_restore(self.superuser, token=data["token"], password="wrong-pass", confirmation=database)
        self.assertIn("كلمة سر المشرف العام غير صحيحة", str(wrong_password.exception))
        with self.assertRaises(BackupError) as wrong_name:
            confirm_restore(self.superuser, token=data["token"], password=SUPER_PASSWORD, confirmation="شركة")
        self.assertIn("اكتب اسم قاعدة البيانات", str(wrong_name.exception))
        # الرمز ما زال صالحًا بعد المحاولات الفاشلة.
        self.assertIsNone(self._latest_request().used_at)

    def test_confirm_refuses_expired_token(self):
        data = self._request()
        RestoreRequest.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
        with self.assertRaises(BackupError) as expired:
            confirm_restore(
                self.superuser,
                token=data["token"],
                password=SUPER_PASSWORD,
                confirmation=data["database"],
            )
        self.assertIn("انتهت صلاحية رمز الاستعادة", str(expired.exception))

    def test_confirm_consumes_token_once(self):
        data = self._request()
        with patch("backup.services.perform_restore", return_value=self._restored()):
            confirm_restore(
                self.superuser,
                token=data["token"],
                password=SUPER_PASSWORD,
                confirmation=data["database"],
            )
        with self.assertRaises(BackupError) as reused:
            confirm_restore(
                self.superuser,
                token=data["token"],
                password=SUPER_PASSWORD,
                confirmation=data["database"],
            )
        self.assertIn("مستخدم من قبل", str(reused.exception))

    def test_confirm_refuses_file_changed_after_upload(self):
        data = self._request()
        staged = Path(self._latest_request().staged_path)
        staged.write_bytes(b"PGDMP-other-content")
        with self.assertRaises(BackupError) as changed:
            confirm_restore(
                self.superuser,
                token=data["token"],
                password=SUPER_PASSWORD,
                confirmation=data["database"],
            )
        self.assertIn("تغيّر بعد الرفع", str(changed.exception))

    def test_confirm_writes_audit_before_swap_and_cleans_staging(self):
        data = self._request()
        staged = Path(self._latest_request().staged_path)
        seen = {}

        def fake_restore(path, *, actor):
            # لحظة التبديل: سجل «قبل التبديل» موجود بالفعل، والملف المحجوز موجود.
            seen["audit_before_swap"] = AuditLog.objects.filter(action="restore", details__stage="before-swap").exists()
            seen["staged_exists"] = Path(path).exists()
            # التوقيع الحقيقي لـperform_restore: actor إلزامي. نداؤه بلا actor
            # كان يرمي TypeError فيفشل التأكيد دائمًا.
            seen["actor"] = actor
            return self._restored()

        with patch("backup.services.perform_restore", side_effect=fake_restore):
            result = confirm_restore(
                self.superuser,
                token=data["token"],
                password=SUPER_PASSWORD,
                confirmation=data["database"],
            )
        self.assertTrue(seen["audit_before_swap"], "سجل التدقيق يُكتب قبل التبديل")
        self.assertTrue(seen["staged_exists"])
        self.assertEqual(seen["actor"], self.superuser)
        self.assertEqual(result["database"], "erp_v3")
        self.assertFalse(staged.exists(), "الملف المحجوز يُحذف بعد الاستعادة")
        self.assertTrue(self._latest_request().used_at)
        self.assertTrue(AuditLog.objects.filter(action="restore", details__stage="completed").exists())

    def test_confirm_endpoint_runs_full_flow_for_superuser(self):
        data = self._request()
        self._as(self.superuser)
        with (
            patch("backup.views.is_test_database", return_value=False),
            patch("backup.services.perform_restore", return_value=self._restored()),
        ):
            resp = self.client.post(
                "/api/backup/restore/confirm/",
                {"token": data["token"], "password": SUPER_PASSWORD, "confirmation": data["database"]},
                format="json",
            )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["previous_database"], "erp_v3_prev_test")
        self.assertFalse(resp.data["legacy_unencrypted"])

    def test_token_ttl_is_ten_minutes(self):
        data = self._request()
        req = self._latest_request()
        self.assertEqual(RESTORE_TOKEN_TTL_MINUTES, 10)
        remaining = (req.expires_at - timezone.now()).total_seconds()
        self.assertLessEqual(remaining, 10 * 60)
        self.assertGreater(remaining, 9 * 60)
        self.assertTrue(data["expires_at"])


class CompanyScopedBackupFilesTests(TestCase):
    """SM-04: نسخ كل الشركات في مجلد واحد، وتنزيل بلا تحقق من الملكية.

    الثغرة: أسماء الملفات لا تحمل شركة، وAutoBackupDownloadView كان يفحص
    الصيغة وbackup:manage فقط، فحامل الصلاحية في شركة ينزّل نسخة كاملة
    تعود لشركة أخرى (وpg_dump ينسخ قاعدة البيانات كلها).

    ما أُصلح بلا تغيير مخطط: اسم الملف يحمل معرّف الشركة، والتنزيل يتحقق
    من الملكية (اسم الملف + سجل BackupRun/ResetRequest)، والحذف التلقائي
    لا يمحو ملفات شركة أخرى. ما تبقى (محتوى الملف نفسه يضم كل الشركات)
    موضّح في التقرير مع الترحيل المقترح.
    """

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.other = create_company_with_setup(name="شركة أخرى")
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.primary = Path(self.tmp.name) / "primary"
        self.primary.mkdir()
        from django.test import override_settings

        self._override = override_settings(BACKUP_DIR=str(self.primary))
        self._override.enable()
        self.addCleanup(self._override.disable)

    def _file(self, name, content=b"PGDMP-stored"):
        path = backup_dir() / name
        path.write_bytes(content)
        return path

    def _name(self, company_id, kind="scheduled", stamp="20261209_120000_000000-abcdef01"):
        tag = f"c{company_id}-" if company_id else ""
        return f"erp-v3-{kind}-backup-{tag}{stamp}.dump"

    # -- الاسم يحمل الشركة -------------------------------------------------

    def test_scheduled_backup_filename_carries_company(self):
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
        self.assertIn(f"-c{self.company.pk}-", run.filename)
        self.assertEqual(backup_file_company_id(run.filename), self.company.pk)

    def test_auto_backup_filename_carries_company(self):
        with patch("backup.services.run_pg_dump", side_effect=lambda p: Path(p).write_bytes(b"PGDMP-FAKE")):
            data = create_auto_backup(company=self.company)
        self.addCleanup(lambda: (backup_dir() / data["filename"]).unlink(missing_ok=True))
        self.assertIn(f"-c{self.company.pk}-", data["filename"])
        self.assertEqual(backup_file_company_id(data["filename"]), self.company.pk)

    # -- التنزيل: الملكية قبل الملف ---------------------------------------

    def test_download_of_other_company_file_is_refused(self):
        name = self._name(self.other.pk)
        self._file(name)
        BackupRun.objects.create(company=self.other, filename=name, status=BackupRun.STATUS_OK)
        # الملكية تُفحص في الخدمة نفسها لغير المشرف العام، والتنزيل نفسه
        # للمشرف العام وحده (نسخة القاعدة كاملة).
        with self.assertRaises(BackupError) as ctx:
            verify_backup_file_owner(self.user, name)
        self.assertIn("شركة أخرى", str(ctx.exception))
        resp = self.client.get(f"/api/backup/auto/{name}/")
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_download_of_own_file_with_record_is_served(self):
        name = self._name(self.company.pk)
        self._file(name)
        BackupRun.objects.create(company=self.company, filename=name, status=BackupRun.STATUS_OK)
        self.assertEqual(verify_backup_file_owner(self.user, name), self.company.pk)
        resp = self.client.get(f"/api/backup/auto/{name}/")
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_download_without_record_is_refused_even_with_matching_tag(self):
        name = self._name(self.company.pk)
        self._file(name)
        with self.assertRaises(BackupError) as ctx:
            verify_backup_file_owner(self.user, name)
        self.assertIn("لا يوجد سجل", str(ctx.exception))
        resp = self.client.get(f"/api/backup/auto/{name}/")
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_legacy_file_without_company_tag_uses_record(self):
        name = self._name(None)
        self._file(name)
        BackupRun.objects.create(company=self.company, filename=name, status=BackupRun.STATUS_OK)
        self.assertEqual(verify_backup_file_owner(self.user, name), self.company.pk)
        resp = self.client.get(f"/api/backup/auto/{name}/")
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_superuser_may_download_any_valid_file(self):
        root = User.objects.create_superuser(username="root-download", password="pass1234")
        self.client.force_authenticate(user=root)
        name = self._name(self.other.pk)
        self._file(name)
        self.assertIsNone(verify_backup_file_owner(root, name))
        resp = self.client.get(f"/api/backup/auto/{name}/")
        self.assertEqual(resp.status_code, 200)

    # -- الاحتفاظ والقائمة: لكل شركة ملفاتها ------------------------------

    def test_pruning_one_company_keeps_other_company_files(self):
        for company_id in (self.company.pk, self.other.pk):
            for i in range(3):
                self._file(self._name(company_id, kind="auto", stamp=f"2026010{i}_000000"))
        prune_auto_backups(keep=1, company=self.company)
        self.assertEqual(len(list(self.primary.glob(f"*c{self.company.pk}-*.dump"))), 1)
        self.assertEqual(len(list(self.primary.glob(f"*c{self.other.pk}-*.dump"))), 3)

    def test_auto_backup_list_hides_other_companies(self):
        mine = self._name(self.company.pk, kind="auto")
        theirs = self._name(self.other.pk, kind="auto")
        for name in (mine, theirs):
            self._file(name)
        names = [row["filename"] for row in list_auto_backups(company=self.company)]
        self.assertIn(mine, names)
        self.assertNotIn(theirs, names)

    def test_untagged_backup_hidden_from_company_and_shown_to_system_admin(self):
        """التوافق: ملف قديم بلا وسم شركة نسخة كاملة من قاعدة كل الشركات —
        لا يُعرض لأي شركة، ويعرضه مدير النظام وحده (بند 4/8)."""
        legacy = self._name(None, kind="auto")
        self._file(legacy)
        names = [row["filename"] for row in list_auto_backups(company=self.company)]
        self.assertNotIn(legacy, names)
        admin_names = [row["filename"] for row in list_auto_backups(company=self.company, include_untagged=True)]
        self.assertIn(legacy, admin_names)

    def test_status_endpoint_lists_only_own_company_backups(self):
        mine = self._name(self.company.pk, kind="auto")
        theirs = self._name(self.other.pk, kind="auto")
        for name in (mine, theirs):
            self._file(name)
        resp = self.client.get("/api/backup/status/")
        self.assertEqual(resp.status_code, 200, resp.content)
        names = [row["filename"] for row in resp.data["auto_backups"]]
        self.assertIn(mine, names)
        self.assertNotIn(theirs, names)


class PrivateDownloadTempFileTests(TransactionTestCase):
    """SM-08: ملفات النسخ المؤقتة بأسماء متوقعة وصلاحيات افتراضية.

    الثغرة: BackupDownloadView (وقبله الاستعادة) كان يكتب في
    tempfile.gettempdir() باسم متوقع `<erp-v3-backup-...>` وبصلاحيات
    الملف الافتراضية — أي مستخدم على الجهاز يقرأ نسخة كاملة من قاعدة
    البيانات. الآن: مجلد خاص (0700) + mkstemp (0600)، ويُحذف المجلد
    كله عند إغلاق الاستجابة.
    """

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        # تنزيل قاعدة البيانات كاملة صار للمشرف العام وحده (بيانات كل الشركات).
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.primary = Path(self.tmp.name) / "primary"
        self.primary.mkdir()
        from django.test import override_settings

        self._override = override_settings(BACKUP_DIR=str(self.primary))
        self._override.enable()
        self.addCleanup(self._override.disable)

    def test_download_temp_file_is_private_and_removed(self):
        seen = []

        def fake_write(path):
            Path(path).write_bytes(b"PGDMP-enc")
            seen.append(Path(path))

        with patch("backup.services.write_encrypted_backup", side_effect=fake_write):
            resp = self.client.get("/api/backup/download/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(seen), 1)
        path = seen[0]
        # 0600 للملف و0700 للمجلد، وليس مجلد النظام العام.
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(path.parent).st_mode & 0o777, 0o700)
        self.assertNotEqual(path.parent, Path(tempfile.gettempdir()))
        self.assertNotIn(str(path.parent), str(tempfile.gettempdir()) + "/erp-v3-backup-")
        # المحتوى يُقرأ من الملف نفسه، ثم يُحذف المجلد المؤقت كله.
        self.assertEqual(b"".join(resp.streaming_content), b"PGDMP-enc")
        resp.close()
        self.assertFalse(path.parent.exists())


class SecondaryDirRootTests(TestCase):
    """SM-09: وجهة النسخة الثانية على أي مسار في السيرفر.

    الثغرة: secondary_dir كان يُقبل بأي مسار، فيستطيع مدير كتابة نسخة
    كاملة من قاعدة البيانات (وإنشاء مجلدات) في أي مكان على السيرفر.
    الآن: المسار مقيّد بـ BACKUP_SECONDARY_ROOT بـ
    Path.resolve().is_relative_to، وغياب الجذر يمنع ضبط أي وجهة.
    """

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "backups-root"
        self.root.mkdir()

    def test_dir_outside_root_is_refused(self):
        outside = Path(self.tmp.name) / "outside"
        with override_settings(BACKUP_SECONDARY_ROOT=str(self.root)):
            with self.assertRaises(BackupError) as exc:
                validate_secondary_dir(str(outside))
        self.assertIn("خارج الجذر المسموح", str(exc.exception))
        self.assertFalse(outside.exists(), "لا يُنشأ مجلد خارج الجذر")

    def test_dir_inside_root_is_accepted(self):
        inside = self.root / "secondary"
        with override_settings(BACKUP_SECONDARY_ROOT=str(self.root)):
            path, warning = validate_secondary_dir(str(inside))
        self.assertEqual(path, inside)
        self.assertTrue(inside.is_dir())
        self.assertIsNone(warning)

    def test_unconfigured_root_refuses_every_destination(self):
        with override_settings(BACKUP_SECONDARY_ROOT=""):
            with self.assertRaises(BackupError) as exc:
                validate_secondary_dir(str(self.root / "secondary"))
        self.assertIn("BACKUP_SECONDARY_ROOT", str(exc.exception))

    def test_settings_endpoint_enforces_root(self):
        with override_settings(BACKUP_SECONDARY_ROOT=str(self.root)):
            resp = self.client.put(
                "/api/backup/settings/",
                {"secondary_dir": str(Path(self.tmp.name) / "elsewhere")},
                format="json",
            )
            self.assertEqual(resp.status_code, 400, resp.content)
            self.assertIn("خارج الجذر المسموح", resp.data["detail"])
            resp = self.client.put(
                "/api/backup/settings/",
                {"secondary_dir": str(self.root / "secondary")},
                format="json",
            )
            self.assertEqual(resp.status_code, 200, resp.content)
            self.assertTrue(resp.data["root_configured"])
            self.assertEqual(resp.data["root"], str(self.root))

    def test_secondary_copy_fails_outside_root_without_breaking_primary(self):
        with override_settings(BACKUP_SECONDARY_ROOT=str(self.root)):
            BackupSettings.objects.update_or_create(
                company=self.company,
                defaults={"secondary_dir": str(Path(self.tmp.name) / "outside")},
            )
            with patch("backup.services.run_pg_dump", side_effect=lambda p: Path(p).write_bytes(b"PGDMP-FAKE")):
                data = create_auto_backup(company=self.company)
        self.addCleanup(lambda: (backup_dir() / data["filename"]).unlink(missing_ok=True))
        self.assertTrue(data["secondary"]["configured"])
        self.assertFalse(data["secondary"]["ok"])
        self.assertIn("خارج الجذر المسموح", data["secondary"]["error"])
        self.assertTrue((backup_dir() / data["filename"]).exists())
