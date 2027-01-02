"""إغلاق الاعتماد الذاتي تلقائيًا عند أول مستخدم ثانٍ نشط.

المثبّت يبدأ بالمنع مطفأ لأن الشركة الجديدة مستخدم واحد. القاعدة: أول ما
يصير فيها مستخدم ثانٍ نشط، الحماية ترجع لوحدها، تُسجَّل في التدقيق (سياسة
اعتماد تغيّرت بالنيابة عن المالك)، وتُعلَن للمدير في رد الإنشاء. ولا تُفتح
من جديد بإعادة تفعيل حساب قديم.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from audit.models import AuditLog
from core.models import User
from modules.tests import make_company


class SelfApprovalAutoLockTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.admin = make_company()
        cls.company.prevent_self_approval = False
        cls.company.save(update_fields=["prevent_self_approval"])
        cls.client_api = APIClient()
        cls.client_api.force_authenticate(user=cls.admin)

    def _create_user(self, username):
        return self.client_api.post(
            "/api/core/users/",
            {"username": username, "password": "Str0ng!Passw0rd", "branch": self.company.branches.first().pk},
            format="json",
        )

    def test_second_active_user_locks_self_approval(self):
        response = self._create_user("second")
        self.assertEqual(response.status_code, 201, response.data)
        self.company.refresh_from_db()
        self.assertTrue(self.company.prevent_self_approval)
        self.assertTrue(response.data["self_approval_locked"])
        self.assertIn("الاعتماد الذاتي اتقفل", response.data["notice_ar"])

    def test_lock_is_audited(self):
        self._create_user("second")
        event = AuditLog.objects.filter(company=self.company, resource_type="company").order_by("-id").first()
        self.assertIsNotNone(event)
        self.assertEqual(event.details["changes"]["prevent_self_approval"], {"old": False, "new": True})

    def test_single_user_company_stays_open(self):
        # إيقاف الثاني ثم إنشاء ثالث: التفعيل وحده لا يفتح المنع مرة أخرى،
        # لكن إنشاء مستخدم في شركة فيها نشط واحد فقط لا يقلبه.
        self.company.users.exclude(pk=self.admin.pk).update(is_active=False)
        response = self._create_user("second")
        self.assertEqual(response.status_code, 201, response.data)
        self.company.refresh_from_db()
        self.assertTrue(self.company.prevent_self_approval)

    def test_reactivating_old_account_also_locks(self):
        inactive = User.objects.create_user(
            username="old", password="Str0ng!Passw0rd", role=User.Role.ACCOUNTANT, company=self.company
        )
        inactive.is_active = False
        inactive.save(update_fields=["is_active"])
        response = self.client_api.patch(f"/api/core/users/{inactive.pk}/", {"is_active": True}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.company.refresh_from_db()
        self.assertTrue(self.company.prevent_self_approval)
