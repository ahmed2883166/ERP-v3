"""تصدير قائمة الموظفين إلى Excel (‏/hr/employees/export/).

الملف يُبنى من نفس استعلام القائمة: نفس البحث، ونفس فلتر الحالة، ونفس
نطاق الفرع — لا أرقام محسوبة في التصدير.
"""

import datetime
import io
from decimal import Decimal

from django.test import TestCase
from openpyxl import load_workbook
from rest_framework.test import APIClient

from hr.models import Employee
from hr.tests import make_company

XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class EmployeeExportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user, cls.roles = make_company()
        cls.emp1 = Employee.objects.create(
            company=cls.company,
            code="E001",
            full_name_ar="موظف نشط",
            branch=cls.branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("30000"),
            currency=cls.company.currency,
            status="active",
        )
        cls.emp2 = Employee.objects.create(
            company=cls.company,
            code="E002",
            full_name_ar="موظف موقوف",
            branch=cls.branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("12000"),
            currency=cls.company.currency,
            status="suspended",
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _export(self, query=""):
        return self.client.get(f"/api/hr/employees/export/{query}")

    def _rows(self, response):
        workbook = load_workbook(io.BytesIO(response.content))
        sheet = workbook.active
        return [list(row) for row in sheet.iter_rows(values_only=True)]

    def test_export_returns_xlsx_with_all_employees(self):
        response = self._export()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], XLSX_TYPE)
        self.assertIn("employees-", response["Content-Disposition"])
        rows = self._rows(response)
        self.assertEqual(
            rows[0],
            [
                "الكود",
                "الاسم",
                "الإدارة",
                "المسمى الوظيفي",
                "الفرع",
                "تاريخ التعيين",
                "الراتب الأساسي",
                "الحالة",
            ],
        )
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[1][0], "E001")
        self.assertEqual(rows[1][1], "موظف نشط")
        self.assertEqual(rows[1][7], "نشط")
        self.assertEqual(rows[2][7], "موقوف")

    def test_export_respects_status_filter_case_insensitively(self):
        # الشاشة ترسل الحالة بحروف صغيرة، والسجلات القديمة محفوظة بحروف كبيرة.
        self.emp1.status = "ACTIVE"
        self.emp1.save(update_fields=["status"])
        rows = self._rows(self._export("?status=active"))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][0], "E001")

    def test_export_respects_search(self):
        rows = self._rows(self._export("?search=E002"))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][0], "E002")
