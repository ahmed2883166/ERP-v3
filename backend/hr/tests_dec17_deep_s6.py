"""بند ١٢: بحث الموظفين بالرقم القومي كان يفك تشفير كل صفوف الشركة.

الرقم القومي مشفّر Fernet (تشفير غير حتمي) فلا يُقارن في العمود. الحل
المعياري: عمود بصمة HMAC-SHA256 (blind index) يُملأ عند الحفظ، والبحث
يطابقها تامًّا — صفر فك تشفير لصفوف غير النتيجة.
"""

from decimal import Decimal
from unittest import mock

from django.apps import apps as django_apps
from django.db import connection
from django.test.utils import CaptureQueriesContext

from core.fields import blind_index, decrypt_value
from hr.models import Employee
from hr.tests import HrTestBase

URL = "/api/hr/employees/"


class NationalIdSearchTests(HrTestBase):
    def _bulk(self, count=1000):
        rows = [
            Employee(
                company=self.company,
                code=f"B{i:05d}",
                full_name_ar=f"موظف {i}",
                branch=self.branch,
                hire_date="2026-01-01",
                basic_salary=Decimal("10000"),
                currency=self.company.currency,
                national_id=f"29001{i:09d}",
            )
            for i in range(count)
        ]
        Employee.objects.bulk_create(rows, batch_size=200)
        # تعبئة البصمة كما تفعل هجرة 0017 على الصفوف القائمة.
        from hr.migrations import __name__ as _pkg  # noqa: F401
        import importlib

        migration = importlib.import_module("hr.migrations.0017_employee_national_id_bidx")
        stub = type("Stub", (), {"connection": connection})()
        migration.fill_blind_index(django_apps, stub)
        return rows

    def test_search_by_national_id_does_not_decrypt_every_row(self):
        rows = self._bulk(1000)
        target = rows[777]
        with mock.patch("core.fields.decrypt_value", wraps=decrypt_value) as spy:
            with CaptureQueriesContext(connection) as ctx:
                response = self.client.get(URL, {"search": target.national_id, "company": self.company.pk})
        self.assertEqual(response.status_code, 200, response.content)
        results = response.data if isinstance(response.data, list) else response.data.get("results", [])
        self.assertEqual([row["code"] for row in results], ["B00777"])
        # ١٠٠٠ صف: لو كان يفك تشفير الكل لكان العدد ١٠٠٠.
        self.assertLessEqual(spy.call_count, 10, spy.call_count)
        self.assertLessEqual(len(ctx.captured_queries), 15, len(ctx.captured_queries))

    def test_blind_index_is_kept_in_sync_on_save(self):
        employee = Employee.objects.create(
            company=self.company,
            code="NID-1",
            full_name_ar="موظف برقم",
            branch=self.branch,
            hire_date="2026-01-01",
            basic_salary=Decimal("10000"),
            currency=self.company.currency,
            national_id="29001010101234",
        )
        employee.refresh_from_db()
        self.assertEqual(employee.national_id_bidx, blind_index("29001010101234"))
        employee.national_id = "29001010109999"
        employee.save()
        employee.refresh_from_db()
        self.assertEqual(employee.national_id_bidx, blind_index("29001010109999"))
