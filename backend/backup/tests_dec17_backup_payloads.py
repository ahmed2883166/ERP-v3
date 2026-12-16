"""بند 4/8 — جرد النسخ وأسماء الملفات ونصوص الأخطاء بيانات إدارة.

ثلاثة مسارات كانت تسرّب لصاحب backup:view/backup:manage الفرعي:
`/status/` (auto_backups + الوجهة الثانية + المجدول)، و`/runs/`
(اسم الملف ونص الخطأ)، و`/schedules/` (last_error). وأخطرها: النسخ
القديمة غير الموسومة بشركة كانت تُعرض لأي شركة، وهي نسخة كاملة من
قاعدة كل الشركات. الآن: الجرد لمدير النسخ على مستوى الشركة وحده،
والملفات غير الموسومة لمدير النظام وحده، ونص الخطأ الخام في السجل لا
في الـAPI.
"""

import tempfile
from pathlib import Path

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from backup.models import BackupRun, BackupSchedule, BackupSettings
from backup.serializers import SAFE_RUN_ERROR, SAFE_SECONDARY_ERROR
from backup.services import AUTO_BACKUP_PREFIX
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role, seed_default_roles
from retail.tests import make_company

STORED_BACKUP = "erp-v3-auto-backup-20261209_120000_000000-abcdef01.dump"
RAW_ERROR = "pg_dump: فشل الكتابة في /srv/private/secondary-dir/x.dump"


def _grant(role, codes):
    for module_code, action in codes:
        RolePermission.objects.get_or_create(
            role=role,
            permission=Permission.objects.get(module__code=module_code, action=action),
        )


class BackupPayloadScopeTests(TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        backup_dir = Path(self._tmp.name)
        override = override_settings(BACKUP_DIR=str(backup_dir))
        override.enable()
        self.addCleanup(override.disable)
        self.backup_dir = backup_dir

        self.company, self.branch, self.admin = make_company()
        self.other_company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_roles(self.company)

        self.branch_role = Role.objects.create(company=self.company, code="branch_backup", name_ar="مسؤول نسخ فرعي")
        _grant(self.branch_role, [("core", "view"), ("backup", "view"), ("backup", "manage")])
        self.branch_user = User.objects.create_user(
            username="branch-backup", password="x", role=User.Role.ACCOUNTANT, company=self.company, branch=self.branch
        )
        assign_role(self.branch_user, self.branch_role, self.company, self.branch)
        self.superuser = User.objects.create_superuser(
            username="root-backup", password="x", company=self.company, branch=self.branch
        )

        (backup_dir / f"{AUTO_BACKUP_PREFIX}c{self.company.pk}-20261216_120000.dump").write_bytes(b"own")
        (backup_dir / f"{AUTO_BACKUP_PREFIX}c{self.other_company.pk}-20261216_130000.dump").write_bytes(b"other")
        (backup_dir / STORED_BACKUP).write_bytes(b"untagged")

        self.client = APIClient()

    def _get(self, user, path):
        self.client.force_authenticate(user=user)
        return self.client.get(path, format="json")

    def _filenames(self, resp):
        return {row["filename"] for row in resp.json()["auto_backups"]}

    # ---------------------------------------------------------------- status
    def test_branch_manager_status_has_no_backup_inventory(self):
        resp = self._get(self.branch_user, "/api/backup/status/")
        self.assertEqual(resp.status_code, 200, resp.content)
        body = resp.json()
        self.assertEqual(body["auto_backups"], [])
        self.assertIsNone(body["secondary"])
        self.assertIsNone(body["scheduler"])
        self.assertFalse(body["system_admin"])

    def test_company_admin_sees_only_own_company_backups(self):
        resp = self._get(self.admin, "/api/backup/status/")
        self.assertEqual(resp.status_code, 200, resp.content)
        names = self._filenames(resp)
        self.assertEqual(names, {f"{AUTO_BACKUP_PREFIX}c{self.company.pk}-20261216_120000.dump"})
        self.assertNotIn(STORED_BACKUP, names)

    def test_untagged_backups_visible_to_system_admin_only(self):
        resp = self._get(self.superuser, "/api/backup/status/")
        self.assertEqual(resp.status_code, 200, resp.content)
        names = self._filenames(resp)
        self.assertIn(STORED_BACKUP, names)
        self.assertIn(f"{AUTO_BACKUP_PREFIX}c{self.company.pk}-20261216_120000.dump", names)
        self.assertNotIn(f"{AUTO_BACKUP_PREFIX}c{self.other_company.pk}-20261216_130000.dump", names)

    def test_status_get_does_not_create_settings_row(self):
        self.assertFalse(BackupSettings.objects.filter(company=self.company).exists())
        resp = self._get(self.admin, "/api/backup/status/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertFalse(BackupSettings.objects.filter(company=self.company).exists())

    def test_branch_manager_cannot_read_secondary_destination(self):
        resp = self._get(self.branch_user, "/api/backup/settings/")
        self.assertEqual(resp.status_code, 403, resp.content)

    # ------------------------------------------------------------------ runs
    def _run(self):
        return BackupRun.objects.create(
            company=self.company,
            filename="erp-v3-scheduled-backup-20261216_120000.dump",
            status=BackupRun.STATUS_FAILED,
            error=RAW_ERROR,
            secondary_status="FAILED",
            secondary_error=RAW_ERROR,
        )

    def test_branch_manager_run_payload_has_no_filename_or_raw_error(self):
        run = self._run()
        resp = self._get(self.branch_user, "/api/backup/runs/")
        self.assertEqual(resp.status_code, 200, resp.content)
        row = next(r for r in resp.json()["results"] if r["id"] == run.pk)
        self.assertIsNone(row["filename"])
        self.assertEqual(row["error"], SAFE_RUN_ERROR)
        self.assertEqual(row["secondary_error"], SAFE_SECONDARY_ERROR)
        self.assertNotIn("/srv/private", resp.content.decode())

    def test_company_admin_run_payload_keeps_detail(self):
        run = self._run()
        resp = self._get(self.admin, "/api/backup/runs/")
        self.assertEqual(resp.status_code, 200, resp.content)
        row = next(r for r in resp.json()["results"] if r["id"] == run.pk)
        self.assertEqual(row["filename"], run.filename)
        self.assertEqual(row["error"], RAW_ERROR)

    # ------------------------------------------------------------- schedules
    def test_branch_manager_schedule_hides_raw_last_error(self):
        schedule = BackupSchedule.objects.create(
            company=self.company, frequency="daily", last_status="FAILED", last_error=RAW_ERROR
        )
        resp = self._get(self.branch_user, "/api/backup/schedules/")
        self.assertEqual(resp.status_code, 200, resp.content)
        row = next(r for r in resp.json()["results"] if r["id"] == schedule.pk)
        self.assertEqual(row["last_error"], SAFE_RUN_ERROR)
        self.assertNotIn("/srv/private", resp.content.decode())

    def test_company_admin_schedule_keeps_raw_last_error(self):
        schedule = BackupSchedule.objects.create(
            company=self.company, frequency="daily", last_status="FAILED", last_error=RAW_ERROR
        )
        resp = self._get(self.admin, "/api/backup/schedules/")
        self.assertEqual(resp.status_code, 200, resp.content)
        row = next(r for r in resp.json()["results"] if r["id"] == schedule.pk)
        self.assertEqual(row["last_error"], RAW_ERROR)
