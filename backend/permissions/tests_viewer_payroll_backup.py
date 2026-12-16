"""فصل صلاحيات المرتبات والنسخ الاحتياطي (قرار أحمد 16/12/2026).

- دور «مشاهدة فقط» لا يرى المرتبات ولا النسخ الاحتياطي افتراضيًا.
- hr:view_payroll صلاحية مستقلة: مشاهدة المرتبات لا تفتح النسخ، والعكس.
- النسخ ثلاث صلاحيات: view (الشاشة/القائمة)، download (تحميل)، restore (استعادة).
- الفرض على السيرفر: الـAPI يرد 403 لا مجرد إخفاء في الواجهة.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from hr.tests import HrTestBase
from permissions.models import Permission, RolePermission
from permissions.services import assign_role, user_has_permission


def _perm(module_code, action):
    return Permission.objects.get(module__code=module_code, action=action)


class ViewerPayrollAndBackupScopeTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self.viewer = User.objects.create_user(
            username="viewer-user",
            password="<redacted>",
            role=User.Role.VIEWER,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.viewer, self.roles["viewer"], self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.viewer)

    def _grant(self, module_code, action):
        RolePermission.objects.get_or_create(role=self.roles["viewer"], permission=_perm(module_code, action))

    def test_viewer_default_has_no_payroll_and_no_backup_view(self):
        codes = {
            rp.permission.code
            for rp in RolePermission.objects.filter(role=self.roles["viewer"]).select_related("permission__module")
        }
        self.assertNotIn("hr:view_payroll", codes)
        self.assertNotIn("backup:view", codes)
        self.assertNotIn("backup:download", codes)
        self.assertNotIn("backup:restore", codes)

    def test_viewer_gets_403_on_payroll_and_backup_endpoints(self):
        # فحص الصلاحية أولًا: مسار التحميل غير ذرّي (pg_dump) ويغلق معاملة
        # الاختبار، فأي استعلام بعده يفشل.
        self.assertFalse(user_has_permission(self.viewer, self.company, "backup", "download"))
        self.assertFalse(user_has_permission(self.viewer, self.company, "backup", "restore"))
        self.assertEqual(self.client.get("/api/hr/payroll-cycles/").status_code, 403)
        self.assertEqual(self.client.get("/api/backup/status/").status_code, 403)
        self.assertEqual(self.client.get("/api/backup/download/").status_code, 403)

    def test_payroll_permission_alone_does_not_open_backup(self):
        self._grant("hr", "view_payroll")
        self.assertEqual(self.client.get("/api/hr/payroll-cycles/").status_code, 200)
        self.assertEqual(self.client.get("/api/backup/status/").status_code, 403)
        self.assertEqual(self.client.get("/api/backup/download/").status_code, 403)

    def test_backup_view_permission_alone_does_not_open_payroll(self):
        self._grant("backup", "view")
        self.assertEqual(self.client.get("/api/backup/status/").status_code, 200)
        self.assertEqual(self.client.get("/api/hr/payroll-cycles/").status_code, 403)

    def test_download_and_restore_are_separate_from_view(self):
        self._grant("backup", "view")
        self.assertTrue(user_has_permission(self.viewer, self.company, "backup", "view"))
        self.assertFalse(user_has_permission(self.viewer, self.company, "backup", "download"))
        self.assertFalse(user_has_permission(self.viewer, self.company, "backup", "restore"))
        from backup.views import BackupDownloadView, BackupRestoreView

        self.assertEqual(BackupDownloadView.required_permission, ("backup", "download"))
        self.assertEqual(BackupRestoreView.required_permission, ("backup", "restore"))
        # التحميل يبقى محميًا فوق الصلاحية بحارس «المشرف العام» (النسخة
        # الكاملة تحوي بيانات كل الشركات) — لا يُفتح بصلاحية وحدها.
        self.assertEqual(self.client.get("/api/backup/download/").status_code, 403)

    def test_admin_still_sees_payroll_and_backup(self):
        self.client.force_authenticate(user=self.user)
        self.assertEqual(self.client.get("/api/hr/payroll-cycles/").status_code, 200)
        self.assertEqual(self.client.get("/api/backup/status/").status_code, 200)


class ExistingRolesKeepPayrollTests(TestCase):
    """الدور غير «مشاهدة فقط» يحتفظ بمشاهدة المرتبات بعد الفصل."""

    def test_roles_with_hr_view_get_view_payroll(self):
        from core.tests_branch_scoping import make_company
        from permissions.services import role_permission_codes

        company, _branch, _admin = make_company()
        from permissions.services import seed_default_roles

        roles = seed_default_roles(company)
        for code in ("accountant", "hr", "finance_manager"):
            codes = role_permission_codes(roles[code])
            if "hr:view" in codes:
                self.assertIn("hr:view_payroll", codes, f"دور {code} فقد مشاهدة المرتبات")
        self.assertNotIn("hr:view_payroll", role_permission_codes(roles["viewer"]))
