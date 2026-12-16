"""بند 4/8 (الجزء الثاني) — نص خطأ النسخ الخام لا يظهر في التنبيهات.

تنبيه `backup_failed` كان يحمل `schedule.last_error` كما هو، وفيه مسار
الوجهة الثانية. والكاش لكل (شركة، فرع) لا لكل مستخدم، فأي حامل
`alerts:view` كان يقرأ النص الخام. الحجب عند التسليم: الرسالة العامة
لغير `backup:manage`، والنص الحقيقي في سجل التدقيق.
"""

from django.core.cache import cache
from django.test import TestCase
from rest_framework.test import APIClient

from alerts.views import BACKUP_ERROR_MASK
from backup.models import BackupSchedule
from core.models import User
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role, seed_default_roles
from retail.tests import make_company

RAW_ERROR = "pg_dump: فشل الكتابة في /srv/private/secondary-dir/x.dump"


def _grant(role, codes):
    for module_code, action in codes:
        RolePermission.objects.get_or_create(
            role=role,
            permission=Permission.objects.get(module__code=module_code, action=action),
        )


class BackupAlertErrorMaskTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.company, self.branch, self.admin = make_company()
        seed_default_roles(self.company)
        self.viewer_role = Role.objects.create(company=self.company, code="alerts_only", name_ar="تنبيهات فقط")
        _grant(self.viewer_role, [("core", "view"), ("alerts", "view")])
        self.viewer = User.objects.create_user(
            username="alerts-viewer", password="x", role=User.Role.ACCOUNTANT, company=self.company, branch=self.branch
        )
        assign_role(self.viewer, self.viewer_role, self.company, self.branch)
        BackupSchedule.objects.create(
            company=self.company,
            frequency="daily",
            last_status="FAILED",
            last_error=RAW_ERROR,
            consecutive_failures=2,
        )
        self.client = APIClient()

    def _alerts(self, user):
        self.client.force_authenticate(user=user)
        resp = self.client.get("/api/alerts/list/", format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp

    def _backup_alert(self, resp):
        return next(a for a in resp.json()["alerts"] if a["kind"] == "backup_failed")

    def test_viewer_without_backup_manage_sees_generic_message(self):
        resp = self._alerts(self.viewer)
        alert = self._backup_alert(resp)
        self.assertEqual(alert["detail"], BACKUP_ERROR_MASK)
        self.assertNotIn("/srv/private", resp.content.decode())

    def test_backup_manager_sees_raw_error(self):
        resp = self._alerts(self.admin)
        alert = self._backup_alert(resp)
        self.assertIn(RAW_ERROR, alert["detail"])
