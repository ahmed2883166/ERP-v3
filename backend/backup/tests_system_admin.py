"""النسخ الاحتياطي والاستعادة والتصفير: صلاحية إدارية على مستوى الشركة، لا دور فرعي.

الثغرة: كل إجراءات النسخ كانت تعتمد على backup:manage + تسجيل الدخول فقط.
لو أُسندت backup:manage لدور مقيّد بفرع، صار حامله يقدر على تنزيل قاعدة
البيانات كاملة أو استعادتها أو تصفير الشركة — وكلها تتجاوز فرعه بكثير.

الآن: التنزيل (اليدوي والمحفوظ)، الاستعادة، التصفير، وجهة النسخة الثانية،
وجداول النسخ تحتاج فوق backup:manage سلطةً على مستوى الشركة كلها: دور عام
غير مقيّد بفرع، أو core:branch_all، أو مشرف عام. الرفض برسالة عربية تذكر
السبب. القراءة غير المؤذية (الحالة، قوائم الجداول وسجل التشغيل) تبقى كما هي.
"""

from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework.test import APIClient

from backup.models import BackupRun, BackupSchedule
from backup.services import (
    ACTION_DOWNLOAD,
    ACTION_RESET,
    BackupNotAllowed,
    assert_system_backup_admin,
    backup_dir,
    confirm_reset,
    perform_restore,
    perform_wipe,
    request_reset,
    system_admin_message,
)
from core.models import Branch, User
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role, seed_default_roles, user_has_permission
from retail.tests import make_company

ADMIN_PASSWORD = "ResetPass123"
STORED_BACKUP = "erp-v3-auto-backup-20261209_120000_000000-abcdef01.dump"


def _grant(role, codes):
    for module_code, action in codes:
        RolePermission.objects.get_or_create(
            role=role,
            permission=Permission.objects.get(module__code=module_code, action=action),
        )


class BackupSystemAdminTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        self.admin.set_password(ADMIN_PASSWORD)
        self.admin.save(update_fields=["password"])
        self.other_branch = Branch.objects.create(company=self.company, name="فرع طنطا")
        seed_default_roles(self.company)

        # دور فرعي: backup:manage مسندة لفرع واحد فقط — نفس ثغرة التقرير.
        self.branch_role = Role.objects.create(company=self.company, code="branch_backup", name_ar="مسؤول نسخ فرعي")
        _grant(
            self.branch_role,
            [
                ("core", "view"),
                ("backup", "view"),
                ("backup", "manage"),
                ("backup", "download"),
                ("backup", "restore"),
            ],
        )
        self.branch_user = User.objects.create_user(
            username="branch-backup",
            password="pass12345",
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.branch_user, self.branch_role, self.company, self.branch)

        # دور عام بلا فرع: إداري على مستوى الشركة (بلا core:branch_all).
        self.general_role = Role.objects.create(company=self.company, code="general_backup", name_ar="مسؤول نسخ عام")
        _grant(
            self.general_role,
            [
                ("core", "view"),
                ("backup", "view"),
                ("backup", "manage"),
                ("backup", "download"),
                ("backup", "restore"),
            ],
        )
        self.general_user = User.objects.create_user(
            username="general-backup",
            password="pass12345",
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.general_user, self.general_role, self.company, None)

        # دور مسند لفرع لكنه يحمل core:branch_all: غير مقيّد بفرع.
        self.branch_all_role = Role.objects.create(
            company=self.company, code="branch_all_backup", name_ar="مسؤول نسخ لكل الفروع"
        )
        _grant(
            self.branch_all_role,
            [("core", "view"), ("core", "branch_all"), ("backup", "view"), ("backup", "manage")],
        )
        self.branch_all_user = User.objects.create_user(
            username="branch-all-backup",
            password="pass12345",
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.branch_all_user, self.branch_all_role, self.company, self.branch)

        self.client = APIClient()

    def tearDown(self):
        stored = backup_dir() / STORED_BACKUP
        if stored.exists():
            stored.unlink()

    # -- أدوات -----------------------------------------------------------

    def _as(self, user):
        self.client.force_authenticate(user=user)

    def _detail(self, resp):
        return resp.json().get("detail", "")

    def _stored_backup(self):
        path = backup_dir() / STORED_BACKUP
        path.write_bytes(b"PGDMP-stored")
        # SM-04: the download requires a record proving the file belongs to the
        # caller's company, which a scheduled run writes in production.
        BackupRun.objects.create(company=self.company, filename=STORED_BACKUP, status=BackupRun.STATUS_OK)
        return path

    # -- الأساس: الدور الفرعي يحمل backup:manage فعلًا ----------------------

    def test_branch_manager_really_holds_backup_manage(self):
        """إثبات أن الرفض سببه النطاق لا غياب الصلاحية."""
        self.assertTrue(user_has_permission(self.branch_user, self.company, "backup", "manage"))
        self._as(self.branch_user)
        resp = self.client.get("/api/backup/status/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertFalse(resp.data["system_admin"])

    # -- التنزيل ---------------------------------------------------------

    def test_branch_manager_cannot_download_full_backup(self):
        self._as(self.branch_user)
        resp = self.client.get("/api/backup/download/")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertEqual(self._detail(resp), system_admin_message(ACTION_DOWNLOAD))
        self.assertIn("على مستوى الشركة", self._detail(resp))
        self.assertIn("backup:manage", self._detail(resp))
        self.assertIn("مقيّد بفرع", self._detail(resp))

    def test_branch_manager_cannot_download_stored_backup(self):
        self._stored_backup()
        self._as(self.branch_user)
        resp = self.client.get(f"/api/backup/auto/{STORED_BACKUP}/")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertEqual(self._detail(resp), system_admin_message(ACTION_DOWNLOAD))

    def test_admin_cannot_download_stored_backup(self):
        """نسخة كاملة من قاعدة البيانات (كل الشركات): المشرف العام وحده."""
        self._stored_backup()
        self._as(self.admin)
        resp = self.client.get(f"/api/backup/auto/{STORED_BACKUP}/")
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_superuser_can_download_stored_backup(self):
        self._stored_backup()
        self.admin.is_superuser = True
        self.admin.save(update_fields=["is_superuser"])
        self._as(self.admin)
        resp = self.client.get(f"/api/backup/auto/{STORED_BACKUP}/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(b"".join(resp.streaming_content), b"PGDMP-stored")

    # -- الاستعادة والتصفير ------------------------------------------------

    def test_branch_manager_cannot_restore(self):
        self._as(self.branch_user)
        upload = SimpleUploadedFile("erp-v3-backup-20261209_120000.dump", b"PGDMP-x")
        resp = self.client.post("/api/backup/restore/", {"file": upload}, format="multipart")
        self.assertEqual(resp.status_code, 403, resp.content)
        # رُفض بالصلاحية قبل حارس قاعدة الاختبار (وإلا لظهرت رسالته).
        self.assertNotIn("الاختبارات", self._detail(resp))

    def test_branch_manager_cannot_request_or_confirm_reset(self):
        self._as(self.branch_user)
        resp = self.client.post("/api/backup/reset/request/", {}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertEqual(self._detail(resp), system_admin_message(ACTION_RESET))
        resp = self.client.post(
            "/api/backup/reset/confirm/",
            {"token": "x", "password": "y", "confirmation": "z"},
            format="json",
        )
        self.assertEqual(resp.status_code, 403, resp.content)

    # -- الإعدادات والجداول ------------------------------------------------

    def test_branch_manager_cannot_change_secondary_dir(self):
        self._as(self.branch_user)
        resp = self.client.put("/api/backup/settings/", {"secondary_dir": ""}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)

    def test_branch_manager_cannot_touch_schedules_but_can_read_them(self):
        schedule = BackupSchedule.objects.create(company=self.company, frequency="daily")
        self._as(self.branch_user)
        resp = self.client.get("/api/backup/schedules/")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.get("/api/backup/runs/")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post("/api/backup/schedules/", {"frequency": "daily", "time_of_day": "03:00"}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        resp = self.client.patch(f"/api/backup/schedules/{schedule.pk}/", {"is_active": False}, format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        resp = self.client.delete(f"/api/backup/schedules/{schedule.pk}/")
        self.assertEqual(resp.status_code, 403, resp.content)
        schedule.refresh_from_db()
        self.assertTrue(schedule.is_active, "الجدول لم يتغير بطلب مرفوض")

    # -- مسار المدير كما هو ------------------------------------------------

    def test_company_admin_keeps_full_workflow(self):
        self._as(self.admin)
        status = self.client.get("/api/backup/status/")
        self.assertEqual(status.status_code, 200, status.content)
        self.assertTrue(status.data["system_admin"])

        # وجهة النسخة الثانية والجداول — كما كانت للمدير.
        settings_resp = self.client.put("/api/backup/settings/", {"secondary_dir": ""}, format="json")
        self.assertEqual(settings_resp.status_code, 200, settings_resp.content)
        created = self.client.post(
            "/api/backup/schedules/",
            {"frequency": "daily", "time_of_day": "03:00", "keep_n": 7},
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.content)
        patched = self.client.patch(f"/api/backup/schedules/{created.data['id']}/", {"is_active": False}, format="json")
        self.assertEqual(patched.status_code, 200, patched.content)
        deleted = self.client.delete(f"/api/backup/schedules/{created.data['id']}/")
        self.assertEqual(deleted.status_code, 204, deleted.content)

    def test_schedule_create_without_company_is_a_clear_400(self):
        """إضافة جدول بلا شركة نشطة (مشرف عام بلا شركة) ترد بـ400 لا 500.

        الواجهة ترسل الطلب بلا company والشركة تُشتق من المستخدم؛ ومن لا
        شركة له كان الطلب يصل إلى قاعدة البيانات فيرد بـ500 بدل رسالة واضحة.
        """
        owner = User.objects.create_superuser(username="owner", password="pass12345")
        self._as(owner)
        resp = self.client.post(
            "/api/backup/schedules/",
            {"frequency": "daily", "time_of_day": "03:00", "keep_n": 7},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(self._detail(resp), "لا توجد شركة نشطة.")
        self.assertEqual(BackupSchedule.objects.count(), 0)

    def test_company_admin_cannot_download_whole_database(self):
        """نسخة قاعدة البيانات كاملة تحتوي بيانات كل الشركات — للمشرف العام وحده."""
        self._as(self.admin)
        download = self.client.get("/api/backup/download/")
        self.assertEqual(download.status_code, 403, download.content)

    def test_superuser_downloads_whole_database(self):
        """تنزيل حقيقي (pg_dump) للمشرف العام — اختبار مستقل: واجهة التنزيل
        خارج معاملة الطلب (non_atomic_requests) فلا يتبع ردَّها استعلام."""
        self.admin.is_superuser = True
        self.admin.save(update_fields=["is_superuser"])
        self._as(self.admin)
        download = self.client.get("/api/backup/download/")
        self.assertEqual(download.status_code, 200)
        self.assertTrue(download["X-Backup-Filename"].startswith("erp-v3-backup-"))

    def test_company_admin_cannot_restore_without_superuser(self):
        # Restore is for the software owner only: a company admin clears the
        # company-wide guard and is then refused for lacking a superuser account.
        self._as(self.admin)
        upload = SimpleUploadedFile("erp-v3-backup-20261209_120000.dump", b"PGDMP-x")
        restore = self.client.post("/api/backup/restore/", {"file": upload}, format="multipart")
        self.assertEqual(restore.status_code, 403, restore.content)
        self.assertIn("superuser", self._detail(restore))

    def test_superuser_restore_passes_permission_gate(self):
        self.admin.is_superuser = True
        self.admin.save(update_fields=["is_superuser"])
        self._as(self.admin)
        upload = SimpleUploadedFile("erp-v3-backup-20261209_120000.dump", b"PGDMP-x")
        restore = self.client.post("/api/backup/restore/", {"file": upload}, format="multipart")
        self.assertEqual(restore.status_code, 400, restore.content)
        self.assertIn("الاختبارات", self._detail(restore))

    def test_general_role_without_branch_is_allowed(self):
        self._as(self.general_user)
        status = self.client.get("/api/backup/status/")
        self.assertEqual(status.status_code, 200, status.content)
        self.assertTrue(status.data["system_admin"])
        resp = self.client.put("/api/backup/settings/", {"secondary_dir": ""}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        # التنزيل آخر طلب في الاختبار (واجهة خارج معاملة الطلب): نسخة القاعدة
        # الكاملة للمشرف العام وحده، ودور عام على شركة واحدة لا يكفي.
        download = self.client.get("/api/backup/download/")
        self.assertEqual(download.status_code, 403)

    def test_branch_all_holder_is_allowed_even_if_role_on_branch(self):
        self._as(self.branch_all_user)
        status = self.client.get("/api/backup/status/")
        self.assertEqual(status.status_code, 200, status.content)
        self.assertTrue(status.data["system_admin"])

    # -- طبقة الخدمة ------------------------------------------------------

    def test_services_refuse_branch_manager(self):
        with self.assertRaises(BackupNotAllowed):
            request_reset(self.branch_user)
        with self.assertRaises(BackupNotAllowed):
            confirm_reset(self.branch_user, token="x", password="y", confirmation="z")
        with self.assertRaises(BackupNotAllowed):
            perform_restore(Path("/nonexistent/erp-v3-backup.dump"), actor=self.branch_user)
        with self.assertRaises(BackupNotAllowed):
            perform_wipe(self.company, actor=self.branch_user)
        # لم يُمحَ شيء بالرفض.
        self.assertTrue(type(self.company).objects.filter(pk=self.company.pk).exists())

    def test_services_allow_company_wide_actors(self):
        for user in (self.admin, self.general_user, self.branch_all_user):
            assert_system_backup_admin(user, self.company, action=ACTION_DOWNLOAD)
