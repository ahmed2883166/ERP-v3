"""company_from_request مع WSGIRequest خام (مسار سياق المسلسلات)."""

from django.test import RequestFactory, TestCase

from core.models import User
from core.permissions import company_from_request
from core.services import create_company_with_setup


class CompanyFromRequestTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="شركة أ")
        self.other = create_company_with_setup(name="شركة ب")
        self.user = User.objects.create_user(username="plain", password="x", company=self.company)
        self.superuser = User.objects.create_user(
            username="root", password="x", is_superuser=True, company=self.company
        )
        self.factory = RequestFactory()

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
