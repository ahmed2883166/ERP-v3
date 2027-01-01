"""بنود مراجعة 2026-12-14 — الدفعة السادسة: الصلاحيات والنسخ الاحتياطي (24-28، 31)."""

import tempfile
from pathlib import Path

from django.conf import settings
from django.test import TestCase, override_settings
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory, APIClient

from accounting.services import seed_default_chart
from audit.models import AuditLog
from backup import services as backup_services
from core.models import Branch, User
from core.permissions import branch_from_request
from core.services import create_company_with_setup
from modules.services import activate_core_modules
from permissions.models import Permission, Role, RolePermission
from permissions.services import (
    assign_role,
    grant_missing_admin_permissions,
    seed_default_roles,
)

PASSWORD = "Str0ng-Pass!2027"


def make_company(name="شركة النسخ"):
    company = create_company_with_setup(name=name, currency_code="EGP", country="EG")
    # عبور رأس السنة: فتح فترات السنة السابقة والقادمة (إعداد اختبارات فقط).
    from core.test_support import open_rollover_periods

    open_rollover_periods(company)
    seed_default_chart(company)
    activate_core_modules(company)
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    admin = User.objects.create_user(
        username="boss", password=PASSWORD, role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(admin, roles["admin"], company, branch)
    return company, branch, admin, roles


class ReservedRoleCodeTests(TestCase):
    """24: دور بكود admin يأخذ كل الصلاحيات من البذر."""

    def setUp(self):
        self.company, self.branch, self.admin, self.roles = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def test_creating_a_role_with_a_reserved_code_is_refused(self):
        resp = self.client.post(
            f"/api/permissions/roles/?company={self.company.id}",
            {"code": "viewer", "name_ar": "دور بكود محجوز", "permission_codes": ["core:view"]},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_seeding_does_not_grant_every_permission_to_a_custom_admin_role(self):
        # شركة بلا بذر افتراضي: دور مخصص بكود admin (حالة قاعدة قائمة).
        bare = create_company_with_setup(name="شركة بلا بذر", currency_code="EGP", country="EG")
        role = Role.objects.create(company=bare, code="admin", name_ar="دور مخصص", is_default=False)
        RolePermission.objects.create(role=role, permission=Permission.objects.get(module__code="core", action="view"))
        granted = grant_missing_admin_permissions(bare)
        self.assertEqual(granted, 0)
        self.assertEqual(role.role_permissions.count(), 1)


class BackupStatusScopeTests(TestCase):
    """25: حالة النسخ مكشوفة لمستخدم فرعي."""

    def setUp(self):
        self.company, self.branch, self.admin, self.roles = make_company()
        self.branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        role = Role.objects.create(company=self.company, code="backup_viewer", name_ar="مشاهد نسخ")
        for code in ("backup:view", "core:view"):
            module_code, action = code.split(":")
            RolePermission.objects.create(
                role=role, permission=Permission.objects.get(module__code=module_code, action=action)
            )
        self.viewer = User.objects.create_user(
            username="backup-viewer",
            password=PASSWORD,
            role=User.Role.VIEWER,
            company=self.company,
            branch=self.branch2,
        )
        assign_role(self.viewer, role, self.company, self.branch2)
        self.client = APIClient()

    def test_status_hides_infrastructure_from_a_branch_user(self):
        self.client.force_authenticate(user=self.viewer)
        resp = self.client.get(f"/api/backup/status/?company={self.company.id}")
        self.assertEqual(resp.status_code, 200, resp.content)
        for key in ("database", "host", "size_bytes", "pg_tools"):
            self.assertNotIn(key, resp.data)

    def test_status_keeps_infrastructure_for_the_company_admin(self):
        self.client.force_authenticate(user=self.admin)
        resp = self.client.get(f"/api/backup/status/?company={self.company.id}")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIn("size_bytes", resp.data)


class UnencryptedRestorePolicyTests(TestCase):
    """26: استعادة نسخة غير مشفرة مقبولة افتراضيًا."""

    def test_policy_is_off_by_default(self):
        self.assertFalse(settings.BACKUP_ALLOW_UNENCRYPTED_RESTORE)

    def test_unencrypted_dump_is_refused_by_default(self):
        work = Path(tempfile.mkdtemp(prefix="b6-"))
        legacy = work / "legacy.dump"
        legacy.write_bytes(backup_services.BACKUP_MAGIC + b"rest-of-dump")
        with self.assertRaises(backup_services.BackupError):
            with backup_services.plain_backup(legacy):
                pass

    @override_settings(BACKUP_ALLOW_UNENCRYPTED_RESTORE=True)
    def test_unencrypted_dump_passes_with_the_explicit_flag(self):
        work = Path(tempfile.mkdtemp(prefix="b6-"))
        legacy = work / "legacy.dump"
        legacy.write_bytes(backup_services.BACKUP_MAGIC + b"rest-of-dump")
        with backup_services.plain_backup(legacy) as (plain, was_encrypted):
            self.assertEqual(Path(plain), legacy)
            self.assertFalse(was_encrypted)


class AuditGapTests(TestCase):
    """27: فجوات تدقيق في النسخ وHR."""

    def setUp(self):
        self.company, self.branch, self.admin, self.roles = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def test_changing_the_secondary_backup_dir_is_audited(self):
        resp = self.client.put(f"/api/backup/settings/?company={self.company.id}", {"secondary_dir": ""}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(AuditLog.objects.filter(resource_type="backup_settings").exists())

    def test_changing_the_leave_policy_is_audited(self):
        resp = self.client.put(f"/api/hr/leave-policy/?company={self.company.id}", {"annual_days": 25}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(AuditLog.objects.filter(resource_type="leave_policy").exists())


class ExplicitOnlyScopeTests(TestCase):
    """31: explicit_only يُرجع كل الفروع لمستخدم محدود بفرع."""

    def test_explicit_only_keeps_the_users_own_branch(self):
        company, _branch, _admin, roles = make_company()
        branch2 = Branch.objects.create(company=company, name="فرع ثانٍ")
        user = User.objects.create_user(
            username="acc-b2", password=PASSWORD, role=User.Role.ACCOUNTANT, company=company, branch=branch2
        )
        assign_role(user, roles["accountant"], company, branch2)
        request = Request(APIRequestFactory().get("/api/reports/anything/"))
        request.user = user
        self.assertEqual(branch_from_request(request, explicit_only=True), branch2)
