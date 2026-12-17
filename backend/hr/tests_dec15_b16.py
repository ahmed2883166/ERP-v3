"""دفعة 16 — سلفة بتاريخ إصدار مستقبلي لا تظهر مصروفة اليوم.

الرصيد المستحق على السلفة يُحسب على تاريخ <= اليوم: سلفة مجدولة للشهر
القادم لم يخرج نقدها بعد، فلا تُظهر مديونية على الموظف اليوم. عند
صرفها في تاريخها يعود الرصيد إلى أصل السلفة.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from hr.models import Employee, EmployeeLoan
from modules.tests import make_company


class FutureDatedLoanTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.company, cls.user = make_company()
        cls.branch = cls.company.branches.filter(is_main=True).first()
        cls.employee = Employee.objects.create(
            company=cls.company,
            code="E-B16",
            full_name_ar="موظف دفعة 16",
            branch=cls.branch,
            hire_date=datetime.date(2025, 1, 1),
            basic_salary=Decimal("10000"),
            currency=cls.company.currency,
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _create_loan(self, issue_date):
        resp = self.client.post(
            "/api/hr/employee-loans/",
            {
                "employee": self.employee.pk,
                "reference": f"LN-{issue_date}",
                "issue_date": str(issue_date),
                "principal": "5000",
                "installment_count": 5,
                "installment_amount": "1000",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return EmployeeLoan.objects.get(pk=resp.data["id"])

    def test_future_loan_has_no_outstanding_balance_today(self):
        loan = self._create_loan(timezone.localdate() + datetime.timedelta(days=30))
        self.assertEqual(loan.outstanding_balance, Decimal("0"))

    def test_today_loan_has_full_outstanding_balance(self):
        loan = self._create_loan(timezone.localdate())
        self.assertEqual(loan.outstanding_balance, Decimal("5000"))
