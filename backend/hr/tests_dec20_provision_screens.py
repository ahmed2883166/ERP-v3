"""بند ١٥/١٢ — شاشات مخصص الإجازات ومخصص نهاية الخدمة تحتاج معاينة قبل الترحيل.

الـAPI كان فيه POST للترحيل وحده، فالمستخدم يفتح الشاشة ولا يعرف من عليه
فرق ولا كم. الاختبارات دي تثبّت ردود GET (المعاينة) اللي بتبني عليها
الشاشتين، وتحذير فرق البدلات في معاينة التأمينات (بند ١١)، واسم الموظف في
صفوف مخصص نهاية الخدمة (الكود وحده لا يقول لأحد من هو).
"""

import datetime
from decimal import Decimal

from accounting.models import AccountingSettings
from accounting.services import get_account, seed_default_chart
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from hr.models import Employee
from hr.services import (
    assign_default_components,
    eos_provision_target,
    seed_company_hr_defaults,
)
from hr.tests import HrTestBase

LEAVE_PROVISION_URL = "/api/hr/employees/leave-provision/"
EOS_PROVISION_URL = "/api/hr/employees/eos-provision/"


class ProvisionPreviewEndpointTests(HrTestBase):
    def test_the_leave_provision_preview_lists_the_difference_per_employee(self):
        self._employee(code="E-P1", basic="30000", hire="2020-01-01")
        response = self.client.get(LEAVE_PROVISION_URL, {"as_of": "2027-03-01"})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.data["as_of"], "2027-03-01")
        self.assertTrue(response.data["rows"], "موظف له رصيد إجازات لازم يظهر بفرق")
        row = response.data["rows"][0]
        self.assertEqual(row["employee_code"], "E-P1")
        self.assertEqual(Decimal(row["posted"]), Decimal("0.00"))
        self.assertEqual(Decimal(row["delta"]), Decimal(row["target"]))
        self.assertGreater(Decimal(response.data["total_delta"]), Decimal("0"))

    def test_posting_the_leave_provision_clears_the_preview(self):
        self._employee(code="E-P2", basic="30000", hire="2020-01-01")
        posted = self.client.post(LEAVE_PROVISION_URL, {"as_of": "2027-03-01"}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        self.assertIsNotNone(posted.data["entry_id"])
        after = self.client.get(LEAVE_PROVISION_URL, {"as_of": "2027-03-01"})
        self.assertEqual(after.data["rows"], [])
        self.assertEqual(Decimal(after.data["total_delta"]), Decimal("0"))

    def test_the_eos_provision_preview_reports_target_posted_and_delta(self):
        self._employee(code="E-P3", basic="30000", hire="2020-01-01")
        response = self.client.get(EOS_PROVISION_URL, {"as_of": "2027-03-01"})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.data["posted"], "0.00")
        self.assertEqual(Decimal(response.data["delta"]), Decimal(response.data["target"]))


class EosProvisionRowNameTests(HrTestBase):
    """صف المخصص لازم يحمل اسم الموظف: الكود وحده لا يقول لأحد من هو.

    شاشة مخصص الإجازات المجاورة تعرض الكود والاسم، والشاشتين في نفس القائمة،
    فجدول بلا اسم يقرأ ناقصًا. شركة سعودية لأن مكافأة مصر التقديرية صفر بلا
    سبب إنهاء (فلا صفوف أصلًا).
    """

    AS_OF = datetime.date(2027, 1, 31)

    def test_each_row_carries_the_employee_name_next_to_the_code(self):
        company = create_company_with_setup(name=unique_company_name(), currency_code="SAR", country="SA")
        seed_default_chart(company)
        seed_company_hr_defaults(company)
        branch = company.branches.filter(is_main=True).first()
        create_fiscal_year(company, 2027)
        employee = Employee.objects.create(
            company=company,
            code="SA001",
            full_name_ar="موظف سعودي",
            branch=branch,
            hire_date=datetime.date(2024, 1, 1),
            basic_salary=Decimal("10000"),
            currency=company.currency,
            is_insured=False,
            insurance_wage=Decimal("0"),
            is_saudi_national=True,
        )
        assign_default_components(employee)
        settings_row = AccountingSettings.objects.get_or_create(company=company)[0]
        settings_row.eos_provision_expense_account = get_account(company, "6200")
        settings_row.eos_provision_account = get_account(company, "2120")
        settings_row.save()

        target, rows = eos_provision_target(company, self.AS_OF)
        self.assertGreater(target, Decimal("0"))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["employee_code"], "SA001")
        self.assertEqual(rows[0]["employee_name"], "موظف سعودي")
        self.assertEqual(Decimal(rows[0]["amount"]), target)


class InsuranceWageWarningTests(HrTestBase):
    def test_the_preview_carries_the_allowance_gap_warning(self):
        from hr.models import EmployeeComponent, PayrollComponent

        employee = self._employee(code="E-P4", basic="5000", insured=True, insurance_wage="5000")
        component = PayrollComponent.objects.create(
            company=self.company,
            code="HOUS-P4",
            name_ar="بدل سكن",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.FIXED,
            default_value=Decimal("1000"),
        )
        EmployeeComponent.objects.create(
            employee=employee,
            component=component,
            value=Decimal("1000"),
            effective_from=employee.hire_date,
            is_active=True,
        )
        response = self.client.get(
            "/api/hr/insurance-settings/",
            {"employee": employee.pk, "on": "2027-03-01"},
        )
        self.assertEqual(response.status_code, 200, response.content)
        warning = response.data.get("wage_warning")
        self.assertIsNotNone(warning, "فرق البدلات لازم يوصل للشاشة")
        self.assertEqual(Decimal(warning["allowances"]), Decimal("1000.00"))
        self.assertEqual(Decimal(warning["expected_wage"]), Decimal("6000.00"))
