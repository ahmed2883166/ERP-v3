"""تدقيق تصدير الموظفين بالرواتب (بند ٥٤ من مراجعة ١٧ ديسمبر).

تصدير الموظفين يحمل عمود الراتب الأساسي، وكان يخرج بلا أي أثر: لا يعرف
أحد من نزّل جدول رواتب الشركة ولا متى ولا بأي نطاق. صار لكل تصدير حدث
تدقيق واحد (action=export، resource_type=employee_export) بعدد الصفوف
الخارجة فعلًا والبحث والحالة والفرع — مثل تصدير ملف البنك والتصدير العام.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from audit.models import AuditLog
from hr.models import Employee
from hr.tests import make_company, make_user


class EmployeeExportAuditTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.branch, cls.user, cls.roles = make_company()
        cls.worker = make_user(cls.company, cls.branch, "hr_viewer", "admin", cls.roles)
        cls.emp1 = Employee.objects.create(
            company=cls.company,
            code="E101",
            full_name_ar="موظف أول",
            branch=cls.branch,
            hire_date=datetime.date(2026, 1, 1),
            basic_salary=Decimal("30000"),
            currency=cls.company.currency,
            status="active",
        )
        cls.emp2 = Employee.objects.create(
            company=cls.company,
            code="E102",
            full_name_ar="موظف ثانٍ",
            branch=cls.branch,
            hire_date=datetime.date(2026, 2, 1),
            basic_salary=Decimal("12000"),
            currency=cls.company.currency,
            status="active",
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.worker)

    def _export(self, query=""):
        return self.client.get(f"/api/hr/employees/export/{query}")

    def test_export_with_salaries_writes_one_audit_event(self):
        before = AuditLog.objects.filter(resource_type="employee_export").count()
        response = self._export()
        self.assertEqual(response.status_code, 200)
        events = AuditLog.objects.filter(resource_type="employee_export")
        self.assertEqual(events.count(), before + 1)
        event = events.order_by("-id").first()
        self.assertEqual(event.action, AuditLog.Action.EXPORT)
        self.assertEqual(event.user_id, self.worker.pk)
        self.assertEqual(event.company_id, self.company.pk)
        self.assertEqual(event.details["rows"], 2)
        self.assertTrue(event.details["includes_salary"])

    def test_export_event_records_the_filters_used(self):
        self._export("?status=active&search=E10")
        event = AuditLog.objects.filter(resource_type="employee_export").order_by("-id").first()
        self.assertEqual(event.details["status"], "active")
        self.assertEqual(event.details["search"], "E10")

    def test_rows_count_is_what_the_file_carries(self):
        """العدد المسجَّل صفوف الملف نفسه لا عدد الموظفين في الشركة."""
        self._export("?status=suspended")
        event = AuditLog.objects.filter(resource_type="employee_export").order_by("-id").first()
        self.assertEqual(event.details["rows"], 0)
