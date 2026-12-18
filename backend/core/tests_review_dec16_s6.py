"""مراجعة 16 ديسمبر — القسم 6، البند 2 (74): `company.activities` كان
حقلًا قابلًا للكتابة في مسلسل الشركة، فـPATCH واحد يفتح نشاطًا بلا ترخيص
وبلا تفعيل موديولات (تقرير نشاط طبي ظهر في القوائم وموديولاته مقفولة)،
ويقبل قيمة نشاط غير معروفة.

الممارسة القياسية: تفعيل نشاط تجاري إجراء مستقل يفحص الترخيص ويفعّل
وحدات النشاط — لا حقل بيانات يُكتب مباشرة.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles


class CompanyActivitiesAreNotWritableTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name=unique_company_name())
        seed_default_chart(cls.company)
        activate_core_modules(cls.company)
        roles = seed_default_roles(cls.company)
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.admin = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=cls.company, branch=cls.branch
        )
        assign_role(cls.admin, roles["admin"], cls.company, cls.branch)
        cls.url = f"/api/core/companies/{cls.company.pk}/"

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.company.refresh_from_db()

    def test_unknown_activity_is_rejected_and_nothing_is_saved(self):
        before = list(self.company.activities or [])
        resp = self.client.patch(self.url, {"activities": ["medical", "not_a_real_activity"]}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("activities", resp.data)
        self.company.refresh_from_db()
        self.assertEqual(list(self.company.activities or []), before)

    def test_other_company_fields_still_update(self):
        resp = self.client.patch(self.url, {"phone": "01000000000"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.company.refresh_from_db()
        self.assertEqual(self.company.phone, "01000000000")
