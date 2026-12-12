"""fixes29 wave5 — تسوية نهاية الخدمة ترفض موظفًا من شركة أخرى."""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from hr.models import Employee
from hr.services import create_eos_settlement, recalculate_eos_settlement
from hr.tests import make_company


class EosEmployeeCompanyTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company(country="SA")
        self.employee = Employee.objects.create(
            company=self.company,
            code="E001",
            full_name_ar="موظف اختبار",
            branch=self.branch,
            hire_date=datetime.date(2020, 1, 1),
            basic_salary=Decimal("10000"),
            currency=self.company.currency,
        )
        self.settlement = create_eos_settlement(
            self.employee,
            termination_date=datetime.date(2027, 1, 1),
            reason="termination",
            unused_leave_days=Decimal("0"),
            actor=self.user,
        )
        other_company, other_branch, _u, _r = make_company(country="SA", username="admin2")
        self.foreign = Employee.objects.create(
            company=other_company,
            code="X1",
            full_name_ar="موظف شركة أخرى",
            branch=other_branch,
            hire_date=datetime.date(2020, 1, 1),
            basic_salary=Decimal("10000"),
            currency=other_company.currency,
        )

    def test_recalculate_refuses_employee_from_another_company(self):
        with self.assertRaises(ValidationError):
            recalculate_eos_settlement(self.settlement, employee=self.foreign)
        self.settlement.refresh_from_db()
        self.assertEqual(self.settlement.employee_id, self.employee.pk)
        self.assertEqual(self.settlement.company_id, self.company.pk)
