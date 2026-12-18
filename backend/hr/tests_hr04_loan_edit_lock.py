"""HR-04: بيانات السلفة المصروفة لا تُعدَّل — الأقساط مبنية عليها.

تعديل الحساب أو الأصل أو الموظف بعد الصرف يوجّه أقساط الخصم إلى الحساب
الجديد، فيبقى 1150 مدينًا بعد تسوية السلفة.
"""

import datetime
from decimal import Decimal

from django.test import override_settings

from accounting.models import ChartOfAccount
from hr.models import EmployeeLoan
from hr.tests import HrTestBase


@override_settings(TEST_TODAY=datetime.date(2027, 12, 31))
class LoanEditAfterDisbursementTests(HrTestBase):
    def _disbursed_loan(self):
        employee = self._employee(code="E001", basic="30000", insurance_wage="30000")
        self._fund("100000")
        resp = self.client.post(
            "/api/hr/employee-loans/",
            {
                "employee": employee.pk,
                "reference": "LOAN-EDIT",
                "issue_date": "2026-12-01",
                "principal": "6000",
                "installment_count": 6,
                "installment_amount": "1000",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        loan_id = resp.data["id"]
        resp = self.client.post(
            f"/api/hr/employee-loans/{loan_id}/disburse/",
            {"treasury_account": self.cash.pk, "disbursement_date": "2027-01-02"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return employee, loan_id

    def test_locked_fields_refused_after_disbursement(self):
        employee, loan_id = self._disbursed_loan()
        other = self._employee(code="E002", basic="20000")
        other_account = (
            ChartOfAccount.objects.filter(company=self.company).exclude(code="1150").order_by("code").first()
        )
        for payload in (
            {"employee": other.pk},
            {"principal": "9999"},
            {"installment_count": 12},
            {"installment_amount": "500"},
            {"issue_date": "2026-12-02"},
            {"receivable_account": other_account.pk},
        ):
            resp = self.client.patch(f"/api/hr/employee-loans/{loan_id}/", payload, format="json")
            self.assertEqual(resp.status_code, 400, (payload, resp.content))
        loan = EmployeeLoan.objects.get(pk=loan_id)
        self.assertEqual(loan.employee_id, employee.pk)
        self.assertEqual(loan.principal, Decimal("6000.0000"))
        self.assertEqual(loan.installment_count, 6)
        self.assertIsNone(loan.receivable_account_id)

    def test_notes_still_editable_after_disbursement(self):
        _employee, loan_id = self._disbursed_loan()
        resp = self.client.patch(f"/api/hr/employee-loans/{loan_id}/", {"notes": "ملاحظة إدارية"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(EmployeeLoan.objects.get(pk=loan_id).notes, "ملاحظة إدارية")
