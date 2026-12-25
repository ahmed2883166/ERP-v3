"""بند ٢٦ — المشاهد كان يقرأ سجل التدقيق كاملًا عبر الـAPI.

الدور «مشاهدة فقط» كان يستلم audit:view ضمن صلاحيات العرض العامة، فيقرأ
/api/audit/logs/ بـ200. المطلوب 403 على السيرفر (لا إخفاء في الواجهة فقط)،
والمدير يبقى يقرأه.
"""

from rest_framework.test import APIClient

from audit.models import AuditLog
from audit.services import log_action
from core.models import User
from hr.tests import HrTestBase
from permissions.models import Permission, RolePermission
from permissions.services import assign_role


def _perm(module_code, action):
    return Permission.objects.get(module__code=module_code, action=action)


class ViewerAuditLogScopeTests(HrTestBase):
    def setUp(self):
        super().setUp()
        self.viewer = User.objects.create_user(
            username="viewer-audit",
            password="<redacted>",
            role=User.Role.VIEWER,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.viewer, self.roles["viewer"], self.company, self.branch)
        log_action(
            user=self.approver,
            company=self.company,
            action=AuditLog.Action.CREATE,
            resource_type="sales_invoice",
            object_id=1,
            label="فاتورة اختبار",
        )
        self.client = APIClient()

    def test_viewer_default_has_no_audit_view(self):
        codes = {
            rp.permission.code
            for rp in RolePermission.objects.filter(role=self.roles["viewer"]).select_related("permission__module")
        }
        self.assertNotIn("audit:view", codes)

    def test_viewer_cannot_read_audit_log_api(self):
        self.client.force_authenticate(user=self.viewer)
        self.assertEqual(self.client.get("/api/audit/logs/").status_code, 403)

    def test_admin_can_still_read_audit_log_api(self):
        self.client.force_authenticate(user=self.approver)
        self.assertEqual(self.client.get("/api/audit/logs/").status_code, 200)
