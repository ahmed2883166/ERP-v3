"""اختبارات بحث الموظفين بالهاتف (?search=).

البحث اليدوي القائم في EmployeeViewSet (كود/اسم عربي/اسم إنجليزي/
رقم قومي مشفَّر) أُضيف إليه حقل الهاتف — هذا الملف يغطي الهاتف فقط،
وبقاء البحث القديم يعمل.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from hr.models import Employee
from hr.tests import make_company


class EmployeePhoneSearchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user, cls.roles = make_company()
        cls.emp1 = Employee.objects.create(
            company=cls.company,
            code="E001",
            full_name_ar="موظف أول",
            full_name_en="First Employee",
            phone="01012345678",
            branch=cls.branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("30000"),
            currency=cls.company.currency,
        )
        cls.emp2 = Employee.objects.create(
            company=cls.company,
            code="E002",
            full_name_ar="موظف ثانٍ",
            full_name_en="Second Employee",
            phone="01198765432",
            branch=cls.branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("30000"),
            currency=cls.company.currency,
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _list(self, query=""):
        return self.client.get(f"/api/hr/employees/{query}")

    def test_search_by_phone_finds(self):
        resp = self._list("?search=01012345678")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual([e["id"] for e in resp.data["results"]], [self.emp1.pk])

    def test_search_by_phone_prefix_finds(self):
        resp = self._list("?search=0119")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual([e["id"] for e in resp.data["results"]], [self.emp2.pk])

    def test_search_by_phone_miss_returns_empty(self):
        resp = self._list("?search=09999999999")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["results"], [])

    def test_existing_search_still_works(self):
        resp = self._list("?search=E001")
        self.assertEqual([e["id"] for e in resp.data["results"]], [self.emp1.pk])
        resp = self._list("?search=موظف ثانٍ")
        self.assertEqual([e["id"] for e in resp.data["results"]], [self.emp2.pk])

    def test_phone_search_combined_with_status(self):
        resp = self._list("?search=01012345678&status=active")
        self.assertEqual([e["id"] for e in resp.data["results"]], [self.emp1.pk])
        resp = self._list("?search=01012345678&status=resigned")
        self.assertEqual(resp.data["results"], [])
