"""fixes30 — إنشاء شركة جديدة: للمشرف العام وحده، وبسطر تدقيق.

كان `POST /api/core/companies/` مفتوحًا لحامل core:manage، وهو ما يملكه
مدير الشركة. فينشئ صفوف شركات يتيمة: بلا فرع ولا مستخدم ولا دليل حسابات،
ولا يراها هو نفسه (قائمته محدودة بشركته)، وبلا أي أثر في سجل التدقيق.
الشركة الكاملة تُنشأ من مسار الإعداد الأولي، فالمسار هنا للمشرف العام وحده
وكل إنشاء يُسجَّل.
"""

from django.test import TestCase
from rest_framework.test import APIClient

from audit.models import AuditLog
from core.models import Company, Currency, User
from purchasing.tests import make_company

COMPANIES_URL = "/api/core/companies/"


class CompanyCreateGuardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.admin = make_company()
        cls.currency = Currency.objects.first()

    def _client(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def _payload(self, name="شركة جديدة"):
        return {"name": name, "currency": self.currency.pk}

    def test_company_manager_cannot_create_another_company(self):
        """مدير الشركة (core:manage) لا ينشئ شركة — 403 وبلا صف ولا تدقيق."""
        before = Company.objects.count()
        resp = self._client(self.admin).post(COMPANIES_URL, self._payload(), format="json")
        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertEqual(Company.objects.count(), before)
        self.assertFalse(AuditLog.objects.filter(resource_type="company", action="create").exists())

    def test_superuser_creates_company_with_audit_row(self):
        """المشرف العام ينشئ شركة، والحدث مسجَّل باسمها وبعملتها."""
        superuser = User.objects.create_superuser(username="root", password="pass1234", email="")
        resp = self._client(superuser).post(COMPANIES_URL, self._payload("شركة المشرف"), format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        created = Company.objects.get(pk=resp.data["id"])
        self.assertEqual(created.name, "شركة المشرف")
        entry = AuditLog.objects.filter(resource_type="company", action="create", object_id=created.pk).first()
        self.assertIsNotNone(entry)
        self.assertEqual(entry.details.get("event"), "company_create")
        self.assertEqual(entry.details.get("snapshot", {}).get("currency_id"), self.currency.pk)
        self.assertEqual(entry.user_id, superuser.pk)
