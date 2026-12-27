"""حذف الموظف: مسموح بلا أي تعامل، ومرفوض بالسبب عند وجود أثر.

كان الحذف يفشل على كل موظف — حتى بلا تعامل — لأن الإسناد التلقائي لبنود
المرتبات (قرار ٢٦/١٢) ينشئ لكل موظف صفوف `EmployeeComponent` محمية بـ
PROTECT، وواجهة الحذف لم تكن تلتقط `ProtectedError` فتردّ خطأ خامًا.

القاعدة (قرار أحمد ٢٧/١٢): الحذف لصاحب الأثر صفر، وبصلاحية hr:edit وحدها،
وبتسجيل في سجل التدقيق، ورسالة رفض تسمّي كل مانع بعدده.
"""

import datetime
from decimal import Decimal

from rest_framework.test import APIClient

from audit.models import AuditLog
from hr.models import (
    Employee,
    EmployeeComponent,
    EmployeeDisciplinary,
    EmployeeInsuranceEvent,
    EmployeeLoan,
)
from hr.tests import HrTestBase, make_user

EMPLOYEES_URL = "/api/hr/employees/"


class EmployeeDeleteTests(HrTestBase):
    def _delete(self, employee, client=None):
        return (client or self.client).delete(f"{EMPLOYEES_URL}{employee.pk}/")

    def test_employee_without_any_effect_is_deleted(self):
        employee = self._employee(code="E950")
        # الإسناد التلقائي موجود: المشتق لا يمنع الحذف.
        self.assertTrue(EmployeeComponent.objects.filter(employee=employee).exists())

        resp = self._delete(employee)

        self.assertEqual(resp.status_code, 204, resp.content)
        self.assertFalse(Employee.objects.filter(pk=employee.pk).exists())
        self.assertFalse(EmployeeComponent.objects.filter(employee_id=employee.pk).exists())

    def test_deletion_is_written_to_the_audit_log(self):
        employee = self._employee(code="E951")
        employee_id = employee.pk
        self._delete(employee)
        event = AuditLog.objects.filter(resource_type="employee", object_id=employee_id, action="delete").first()
        self.assertIsNotNone(event)
        self.assertIn(employee.full_name_ar, event.label)
        self.assertEqual(event.user_id, self.user.pk)

    def test_deleted_employee_disappears_from_the_list(self):
        employee = self._employee(code="E952")
        self._delete(employee)
        resp = self.client.get(EMPLOYEES_URL)
        self.assertEqual(resp.status_code, 200, resp.content)
        codes = (
            [row["code"] for row in resp.data["results"]]
            if "results" in resp.data
            else [row["code"] for row in resp.data]
        )
        self.assertNotIn("E952", codes)

    def test_payroll_result_blocks_the_deletion_and_names_the_reason(self):
        employee = self._employee(code="E953")
        cycle_id = self._cycle()
        self.client.post(f"/api/hr/payroll-cycles/{cycle_id}/calculate/", {}, format="json")

        resp = self._delete(employee)

        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مرتبات", str(resp.data))
        self.assertTrue(Employee.objects.filter(pk=employee.pk).exists())

    def test_loan_blocks_the_deletion_and_names_the_reason(self):
        employee = self._employee(code="E954")
        EmployeeLoan.objects.create(
            employee=employee,
            company=self.company,
            reference="LOAN-1",
            issue_date=datetime.date(2026, 1, 5),
            principal=Decimal("1000"),
            installment_count=2,
            installment_amount=Decimal("500"),
            outstanding_balance=Decimal("1000"),
        )

        resp = self._delete(employee)

        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("سلفة", str(resp.data))
        self.assertTrue(Employee.objects.filter(pk=employee.pk).exists())

    def test_disciplinary_action_blocks_the_deletion(self):
        employee = self._employee(code="E955")
        EmployeeDisciplinary.objects.create(
            employee=employee,
            action=EmployeeDisciplinary.Action.WARNING,
            action_date=datetime.date(2026, 1, 10),
            description="تأخير متكرر",
        )

        resp = self._delete(employee)

        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("جزاء", str(resp.data))

    def test_insurance_event_blocks_the_deletion(self):
        employee = self._employee(code="E956")
        EmployeeInsuranceEvent.objects.create(
            employee=employee,
            action=EmployeeInsuranceEvent.Action.ENROLL,
            event_date=datetime.date(2026, 1, 1),
            insurance_wage_snapshot=Decimal("9000"),
        )

        resp = self._delete(employee)

        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("حدث تأميني", str(resp.data))

    def test_hr_role_deletes_with_edit_permission_only(self):
        """دور HR عنده hr:edit وليس hr:delete — الحذف بلا أثر مسموح له."""
        employee = self._employee(code="E957")
        hr_user = make_user(self.company, self.branch, "hrdelete", "hr", self.roles)
        client = APIClient()
        client.force_authenticate(user=hr_user)

        resp = self._delete(employee, client=client)

        self.assertEqual(resp.status_code, 204, resp.content)

    def test_viewer_cannot_delete(self):
        employee = self._employee(code="E958")
        viewer = make_user(self.company, self.branch, "viewerdelete", "viewer", self.roles)
        client = APIClient()
        client.force_authenticate(user=viewer)

        resp = self._delete(employee, client=client)

        self.assertEqual(resp.status_code, 403, resp.content)
        self.assertTrue(Employee.objects.filter(pk=employee.pk).exists())
