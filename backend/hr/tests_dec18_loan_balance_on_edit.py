"""الرصيد المستحق لسلفة يُعاد حسابه عند تعديل أساسه فقط، وقبل الصرف فقط.

كان يُضبط عند الإنشاء فقط: تعديل الأصل قبل الصرف يترك الرصيد على القيمة
القديمة. والحل لا يجوز أن يوسّع: تعديل الملاحظات لا يعيد الرصيد بعد خصم
قسط، وسلفة ملغاة/مسددة لا يُستعاد رصيدها.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from hr.models import Employee, EmployeeLoan
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles


class LoanBalanceOnEditTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name())
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="loan-admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        self.employee = Employee.objects.create(
            company=self.company,
            branch=self.branch,
            code="EMP-LOAN-1",
            full_name_ar="موظف سلفة",
            hire_date=datetime.date(2025, 1, 1),
            currency=self.company.currency,
            basic_salary=Decimal("10000"),
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _create(self, principal="10000", issue_date=None):
        resp = self.client.post(
            "/api/hr/employee-loans/",
            {
                "employee": self.employee.pk,
                "reference": "LOAN-1",
                "issue_date": issue_date or str(datetime.date.today()),
                "principal": principal,
                "installment_count": 10,
                "installment_amount": "1000",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return EmployeeLoan.objects.get(pk=resp.data["id"])

    def _patch(self, loan, **payload):
        return self.client.patch(f"/api/hr/employee-loans/{loan.pk}/", payload, format="json")

    def test_editing_principal_updates_outstanding_balance(self):
        loan = self._create()
        resp = self._patch(loan, principal="20000")
        self.assertEqual(resp.status_code, 200, resp.content)
        loan.refresh_from_db()
        self.assertEqual(loan.outstanding_balance, Decimal("20000"))

    def test_future_issue_date_edited_to_past_restores_balance(self):
        future = datetime.date.today() + datetime.timedelta(days=30)
        loan = self._create(issue_date=str(future))
        self.assertEqual(loan.outstanding_balance, Decimal("0"))
        resp = self._patch(loan, issue_date=str(datetime.date.today()))
        self.assertEqual(resp.status_code, 200, resp.content)
        loan.refresh_from_db()
        self.assertEqual(loan.outstanding_balance, Decimal("10000"))

    def test_editing_other_fields_does_not_reset_partial_balance(self):
        loan = self._create()
        EmployeeLoan.objects.filter(pk=loan.pk).update(outstanding_balance=Decimal("7000"))
        resp = self._patch(loan, notes="ملاحظة إدارية")
        self.assertEqual(resp.status_code, 200, resp.content)
        loan.refresh_from_db()
        self.assertEqual(loan.outstanding_balance, Decimal("7000"))

    def test_cancelled_loan_balance_is_not_restored(self):
        loan = self._create()
        EmployeeLoan.objects.filter(pk=loan.pk).update(
            status=EmployeeLoan.Status.CANCELLED, outstanding_balance=Decimal("0")
        )
        resp = self._patch(loan, principal="20000")
        self.assertIn(resp.status_code, (200, 400), resp.content)
        loan.refresh_from_db()
        self.assertEqual(loan.status, EmployeeLoan.Status.CANCELLED)
        self.assertEqual(loan.outstanding_balance, Decimal("0"))

    def test_disbursed_loan_principal_edit_is_refused(self):
        loan = self._create()
        EmployeeLoan.objects.filter(pk=loan.pk).update(disbursed_at=datetime.datetime.now(datetime.UTC))
        resp = self._patch(loan, principal="20000")
        self.assertEqual(resp.status_code, 400, resp.content)
        loan.refresh_from_db()
        self.assertEqual(loan.outstanding_balance, Decimal("10000"))
