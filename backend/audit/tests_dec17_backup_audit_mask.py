"""بند 4/8 (الجزء الثاني) — اسم ملف النسخة ومسار الوجهة الثانية في سجل التدقيق.

أحداث النسخ تكتب `label` = اسم الملف، وتفاصيل فيها `secondary` (ومسار
الوجهة الثانية). وكانت تُعرض لأي حامل `audit:view`. الآن تُعرض لمن يملك
`backup:manage` وحده، وغير ذلك اسم عام وتفاصيل بلا مسارات — وباقي
الأحداث كما هي.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from audit.services import log_action
from core.models import User
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role, seed_default_roles
from retail.tests import make_company

FILENAME = "erp-v3-auto-backup-c99-20261216_120000.dump"
SECONDARY = {"configured": True, "ok": False, "path": "/srv/private/secondary-dir/x.dump", "error": "boom"}


def _grant(role, codes):
    for module_code, action in codes:
        RolePermission.objects.get_or_create(
            role=role,
            permission=Permission.objects.get(module__code=module_code, action=action),
        )


def rows(resp):
    return resp.data["results"] if isinstance(resp.data, dict) and "results" in resp.data else resp.data


class BackupAuditMaskTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin = make_company()
        seed_default_roles(self.company)
        self.auditor_role = Role.objects.create(company=self.company, code="audit_only", name_ar="تدقيق فقط")
        _grant(self.auditor_role, [("core", "view"), ("audit", "view")])
        self.auditor = User.objects.create_user(
            username="audit-viewer", password="x", role=User.Role.ACCOUNTANT, company=self.company, branch=self.branch
        )
        assign_role(self.auditor, self.auditor_role, self.company, self.branch)
        # مدقّق على مستوى الشركة (إسناد بلا فرع) وليس مدير نسخ: يرى الحدث
        # (ليس مقيّدًا بفرع) لكن بحقول مخفية.
        self.wide_role = Role.objects.create(company=self.company, code="audit_wide", name_ar="تدقيق كل الفروع")
        _grant(self.wide_role, [("core", "view"), ("core", "branch_all"), ("audit", "view")])
        self.company_auditor = User.objects.create_user(
            username="audit-wide", password="x", role=User.Role.ACCOUNTANT, company=self.company, branch=self.branch
        )
        assign_role(self.company_auditor, self.wide_role, self.company, self.branch)
        self.backup_event = log_action(
            user=self.admin,
            company=self.company,
            action="backup",
            resource_type="backup",
            label=FILENAME,
            details={"size": 10, "secondary": SECONDARY},
            branch=self.branch,
        )
        self.other_event = log_action(
            user=self.admin,
            company=self.company,
            action="update",
            resource_type="customer",
            label="عميل اختبار",
            details={"note": "ظاهر"},
            branch=self.branch,
        )
        self.client = APIClient()

    def _rows(self, user):
        self.client.force_authenticate(user=user)
        resp = self.client.get("/api/audit/logs/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return {row["id"]: row for row in rows(resp)}

    def test_branch_auditor_does_not_see_backup_events_at_all(self):
        data = self._rows(self.auditor)
        self.assertNotIn(self.backup_event.pk, data)
        # حدث غير النسخ كما هو.
        self.assertEqual(data[self.other_event.pk]["label"], "عميل اختبار")

    def test_company_auditor_without_backup_manage_sees_no_filename_or_path(self):
        data = self._rows(self.company_auditor)
        row = data[self.backup_event.pk]
        self.assertNotEqual(row["label"], FILENAME)
        self.assertNotIn("secondary", row["details"])
        self.assertEqual(row["details"], {"size": 10})

    def test_backup_manager_sees_full_backup_event(self):
        data = self._rows(self.admin)
        row = data[self.backup_event.pk]
        self.assertEqual(row["label"], FILENAME)
        self.assertEqual(row["details"]["secondary"]["path"], SECONDARY["path"])
