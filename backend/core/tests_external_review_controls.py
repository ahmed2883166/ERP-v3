"""اختبارات انحدار لثغرات المراجعة الخارجية في نواة النظام (CR-01…CR-05).

كل اختبار هنا يفشل على الكود قبل الإصلاح ويمر بعده:
- CR-01: تعديل «منع اعتماد المنشئ لمستنده» من واجهة الشركات كان متاحًا
  لصاحب core.manage، فيعطّله ثم يعتمد مستنده بنفسه.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from audit.models import AuditLog
from core.models import User
from core.tests_branch_scoping import make_company


class PreventSelfApprovalGuardTests(TestCase):
    """CR-01: إعداد فصل الأدوار لا يغيّره إلا المشرف العام، والتغيير يُسجَّل."""

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.url = f"/api/core/companies/{self.company.pk}/"

    def _superuser_client(self):
        root = User.objects.create_superuser(
            username="root",
            password="<redacted>",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        client = APIClient()
        client.force_authenticate(user=root)
        return root, client

    def test_manager_cannot_disable_prevent_self_approval(self):
        self.assertTrue(self.company.prevent_self_approval)
        resp = self.client.patch(self.url, {"prevent_self_approval": False}, format="json")
        self.assertEqual(resp.status_code, 403, resp.data)
        self.assertIn("للمشرف العام", str(resp.data))
        self.company.refresh_from_db()
        self.assertTrue(self.company.prevent_self_approval)

    def test_manager_can_send_the_same_value_and_edit_other_fields(self):
        resp = self.client.patch(self.url, {"prevent_self_approval": True, "phone": "01000000000"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.data)
        self.company.refresh_from_db()
        self.assertEqual(self.company.phone, "01000000000")
        self.assertTrue(self.company.prevent_self_approval)

    def test_superuser_change_writes_audit_row_with_old_new_and_actor(self):
        root, client = self._superuser_client()
        resp = client.patch(self.url, {"prevent_self_approval": False}, format="json")
        self.assertEqual(resp.status_code, 200, resp.data)
        self.company.refresh_from_db()
        self.assertFalse(self.company.prevent_self_approval)
        entry = AuditLog.objects.filter(resource_type="company", action="update").order_by("-id").first()
        self.assertIsNotNone(entry)
        self.assertEqual(entry.details.get("event"), "prevent_self_approval_changed")
        self.assertEqual(entry.details.get("old_value"), True)
        self.assertEqual(entry.details.get("new_value"), False)
        self.assertEqual(entry.details.get("actor_username"), root.username)
        self.assertEqual(entry.user_id, root.pk)
