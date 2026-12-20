"""L-011: سجل البريد وإرسال الاختبار سطح على مستوى الشركة لمستخدم مقيّد بفرع.

العيب على الكود:
- `EmailLogViewSet` بلا أي حارس فرع: أي مستخدم عنده `notifications:view`
  من أي فرع يقرأ سجل بريد الشركة كله — رسائل لعملاء وموردين من كل الفروع.
- `send_test` كذلك: مدير فرع يرسل بريدًا باسم الشركة لأي عنوان.
- السجل نفسه بلا حقل فرع (`EmailLog` ما فيهاش branch)، فمافيش تصفية
  فرع ممكنة على البيانات.

الإصلاح: السطح يُقيَّد بمن يرى كل الفروع (`can_view_all_branches`) —
مدير الشركة — حتى يبقى للسجل فرع يُصفّى به.
"""

from django.core.cache import cache
from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from notifications.models import EmailLog
from permissions.models import Permission, Role, RolePermission
from permissions.services import assign_role
from retail.tests import make_company

LOGS_URL = "/api/notifications/logs/"
SEND_URL = "/api/notifications/logs/send-test/"


class EmailLogCompanyLevelSurfaceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()
        mail_role = Role.objects.create(company=cls.company, code="mail_reader", name_ar="قارئ سجل البريد")
        for module_code, action in (("notifications", "view"), ("notifications", "manage")):
            RolePermission.objects.create(
                role=mail_role, permission=Permission.objects.get(module__code=module_code, action=action)
            )
        cls.branch_user = User.objects.create_user(
            username="branch-mail",
            password="pass12345",
            role=User.Role.VIEWER,
            company=cls.company,
            branch=cls.branch,
        )
        assign_role(cls.branch_user, mail_role, cls.company, cls.branch)
        cls.log = EmailLog.objects.create(
            company=cls.company,
            to="customer@example.com",
            subject="فاتورة بيع",
            event="invoice",
            status=EmailLog.Status.SENT,
        )

    def setUp(self):
        cache.clear()

    def tearDown(self):
        cache.clear()

    def _client(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def test_branch_user_cannot_list_the_company_email_log(self):
        resp = self._client(self.branch_user).get(LOGS_URL)

        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("مستوى الشركة", str(resp.data))

    def test_branch_user_cannot_read_a_single_email_log(self):
        resp = self._client(self.branch_user).get(f"{LOGS_URL}{self.log.pk}/")

        self.assertEqual(resp.status_code, 403, resp.content)

    def test_branch_user_cannot_send_a_test_email_as_the_company(self):
        resp = self._client(self.branch_user).post(SEND_URL, {"to": "someone@example.com"}, format="json")

        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertIn("مستوى الشركة", str(resp.data))

    def test_company_manager_still_reads_the_log(self):
        """الحارس ما يقفلش السطح على مدير الشركة نفسه."""
        resp = self._client(self.admin).get(LOGS_URL)

        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.data.get("results", resp.data) if isinstance(resp.data, dict) else resp.data
        self.assertEqual(len(rows), 1)
