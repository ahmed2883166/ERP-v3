"""company_from_request مع WSGIRequest خام (مسار سياق المسلسلات)."""

from django.test import RequestFactory, TestCase

from core.models import User
from core.permissions import company_from_request
from core.services import create_company_with_setup


class CompanyFromRequestTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company = create_company_with_setup(name="شركة أ")
        cls.other = create_company_with_setup(name="شركة ب")
        cls.user = User.objects.create_user(username="plain", password="x", company=cls.company)
        cls.superuser = User.objects.create_user(username="root", password="x", is_superuser=True, company=cls.company)
        cls.factory = RequestFactory()

    def setUp(self):
        # كائنات تُعدَّل داخل الاختبارات: تُقرأ من جديد قبل كل اختبار.
        self.company.refresh_from_db()
        self.other.refresh_from_db()

    def test_raw_wsgi_request_returns_user_company(self):
        request = self.factory.get("/api/contracting/projects/")
        request.user = self.user
        self.assertEqual(company_from_request(request), self.company)

    def test_raw_wsgi_request_honours_company_param_for_superuser(self):
        request = self.factory.get("/api/contracting/projects/", {"company": self.other.pk})
        request.user = self.superuser
        self.assertEqual(company_from_request(request), self.other)

    def test_request_without_user_returns_none(self):
        request = self.factory.get("/api/contracting/projects/")
        self.assertIsNone(company_from_request(request))

    def test_anonymous_user_returns_none(self):
        request = self.factory.get("/api/contracting/projects/")
        request.user = User()
        self.assertIsNone(company_from_request(request))
