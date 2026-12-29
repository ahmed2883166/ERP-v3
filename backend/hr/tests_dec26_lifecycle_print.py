"""ورقة «دورة حياة الموظف» المطبوعة.

قرار أحمد (٢٦ ديسمبر ٢٠٢٦): ورقة رسمية تُطبع من كارت الموظف وتحكي حياته
بالتواريخ — التعيين، تعديلات الأساسي، تعديلات الأجر التأميني، الاشتراك
والإيقاف، البنود المسندة وفترات سريانها، وإنهاء الخدمة.

الاختبارات هنا تحمي ثلاث دعاوى:
1. الأرقام من السجلات المؤرخة (تاريخ كل تعديل) لا من الحالة الحالية.
2. الصلاحية `hr:view_payroll` ونطاق الفرع كما في باقي شاشات HR.
3. الورقة تُطبع كـHTML رسمي (A4/RTL) لا كشاشة عرض.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core.models import Branch
from hr.models import (
    Employee,
    EmployeeComponent,
    EmployeeInsuranceEvent,
    EmployeeSalaryHistory,
    EndOfServiceSettlement,
    PayrollComponent,
)
from hr.lifecycle import employee_lifecycle_sheet
from hr.services import assign_default_components
from hr.tests import make_company, make_user


def make_employee(company, branch, code, **kwargs):
    employee = Employee.objects.create(
        company=company,
        code=code,
        full_name_ar=f"موظف {code}",
        branch=branch,
        hire_date=kwargs.pop("hire_date", datetime.date(2024, 3, 1)),
        basic_salary=kwargs.pop("basic_salary", Decimal("10000")),
        currency=company.currency,
        **kwargs,
    )
    assign_default_components(employee)
    return employee


@override_settings(TEST_TODAY=datetime.date(2026, 12, 26))
class EmployeeLifecycleSheetTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.admin, self.roles = make_company()
        self.employee = make_employee(self.company, self.branch, "E-LC-1")
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)
        self.url = f"/api/hr/employees/{self.employee.pk}/lifecycle-print/"

    def test_sheet_is_printable_html_with_dated_records(self):
        EmployeeSalaryHistory.objects.create(
            employee=self.employee,
            effective_date=datetime.date(2025, 1, 1),
            previous_salary=Decimal("9000"),
            new_salary=Decimal("10000"),
            change_type=EmployeeSalaryHistory.ChangeType.ANNUAL,
            reason="زيادة سنوية",
        )
        EmployeeInsuranceEvent.objects.create(
            employee=self.employee,
            action=EmployeeInsuranceEvent.Action.WAGE_CHANGE,
            event_date=datetime.date(2026, 1, 1),
            insurance_wage_snapshot=Decimal("8000"),
            previous_wage_snapshot=Decimal("7000"),
            notes="مراجعة يناير",
        )
        component = PayrollComponent.objects.create(
            company=self.company,
            code="HOUSING-LC",
            name_ar="بدل سكن",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.FIXED,
            default_value=Decimal("1500"),
        )
        EmployeeComponent.objects.create(
            employee=self.employee,
            component=component,
            value=Decimal("1500"),
            effective_from=datetime.date(2025, 1, 1),
        )
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIn("text/html", response["Content-Type"])
        body = response.content.decode()
        self.assertIn("دورة حياة الموظف", body)
        self.assertIn("E-LC-1", body)
        # كل حدث بتاريخه المعروف، لا بتاريخ اليوم.
        for expected in ("01/03/2024", "01/01/2025", "01/01/2026", "بدل سكن", "زيادة سنوية", "مراجعة يناير"):
            self.assertIn(expected, body)

    def test_requires_payroll_permission(self):
        viewer = make_user(self.company, self.branch, "viewer_lc", "viewer", self.roles)
        client = APIClient()
        client.force_authenticate(user=viewer)
        response = client.get(self.url)
        self.assertEqual(response.status_code, 403, response.content)

    def test_branch_scope_is_respected(self):
        other_branch = Branch.objects.create(company=self.company, name="فرع ثانٍ للورقة")
        outsider = make_employee(self.company, other_branch, "E-LC-2")
        response = self.client.get(f"/api/hr/employees/{outsider.pk}/lifecycle-print/")
        self.assertEqual(response.status_code, 404, response.content)

    def test_summary_sums_only_fixed_amounts(self):
        """الملخص = أساسي + استحقاقات محددة − استقطاعات محددة، بلا قواعد."""
        earning = PayrollComponent.objects.create(
            company=self.company,
            code="HOUSING-SUM",
            name_ar="بدل سكن",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.FIXED,
            default_value=Decimal("1500"),
        )
        deduction = PayrollComponent.objects.create(
            company=self.company,
            code="LOAN-SUM",
            name_ar="خصم سلفة",
            kind=PayrollComponent.Kind.DEDUCTION,
            method=PayrollComponent.Method.FIXED,
            default_value=Decimal("500"),
        )
        EmployeeComponent.objects.create(
            employee=self.employee,
            component=earning,
            value=Decimal("1500"),
            effective_from=datetime.date(2025, 1, 1),
        )
        EmployeeComponent.objects.create(
            employee=self.employee,
            component=deduction,
            value=Decimal("500"),
            effective_from=datetime.date(2025, 1, 1),
        )
        summary = employee_lifecycle_sheet(self.employee)["summary"]
        self.assertEqual(summary["basic"], "10,000.00")
        self.assertEqual(summary["earnings"], "1,500.00")
        self.assertEqual(summary["deductions"], "500.00")
        # 10,000 + 1,500 − 500 — الضريبة والتأمينات «بالقواعد» خارج الجمع.
        self.assertEqual(summary["defined_total"], "11,000.00")

    def test_rules_based_components_are_not_in_the_total(self):
        """بند الضريبة/التأمينات يظهر «بالقواعد» ولا يدخل الإجمالي."""
        sheet = employee_lifecycle_sheet(self.employee)
        statutory = [row for row in sheet["components"] if row["amount"] == "بالقواعد"]
        self.assertTrue(statutory, "البنود القانونية ما ظهرتش «بالقواعد»")
        self.assertIn("بند ضريبة كسب العمل", {row["name"] for row in statutory})
        # الإجمالي = الأساسي وحده: مفيش استحقاقات ولا استقطاعات محددة.
        self.assertEqual(sheet["summary"]["defined_total"], "10,000.00")
        body = self.client.get(self.url).content.decode()
        self.assertIn("بالقواعد", body)

    def test_component_row_is_dated_by_effective_date_not_entry_date(self):
        """تاريخ الإسناد على الورقة = تاريخ السريان، ويوم التسجيل في الملاحظات."""
        component = PayrollComponent.objects.create(
            company=self.company,
            code="TRANSPORT-LC",
            name_ar="بدل انتقال",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.FIXED,
            default_value=Decimal("800"),
        )
        EmployeeComponent.objects.create(
            employee=self.employee,
            component=component,
            value=Decimal("800"),
            effective_from=datetime.date(2025, 1, 1),
        )
        row = next(
            row
            for row in employee_lifecycle_sheet(self.employee)["rows"]
            if row["kind"] == "إسناد بند" and row["item"].startswith("بدل انتقال")
        )
        self.assertEqual(row["date"], datetime.date(2025, 1, 1))
        self.assertIn("01/01/2025", row["notes"])
        self.assertIn("سُجّل في", row["notes"])

    def test_termination_amounts_are_on_the_sheet(self):
        """أرقام الإنهاء نفسها: المكافأة · بدل الإجازات · خصم السلف · الصافي."""
        EndOfServiceSettlement.objects.create(
            company=self.company,
            employee=self.employee,
            termination_date=datetime.date(2026, 6, 30),
            reason=EndOfServiceSettlement.Reason.RESIGNATION,
            years_of_service=Decimal("2.33"),
            months_due=Decimal("1.17"),
            salary_snapshot=Decimal("10000"),
            eos_amount=Decimal("11666.67"),
            unused_leave_days=Decimal("4"),
            unused_leave_amount=Decimal("2000"),
            loan_deduction=Decimal("500"),
            net_amount=Decimal("13166.67"),
        )
        row = next(row for row in employee_lifecycle_sheet(self.employee)["rows"] if row["kind"] == "إنهاء خدمة")
        self.assertEqual(row["date"], datetime.date(2026, 6, 30))
        self.assertEqual(row["new"], "13,166.67")
        self.assertIn("11,666.67", row["notes"])
        self.assertIn("2,000.00", row["notes"])
        self.assertIn("500.00", row["notes"])

    def test_first_enrollment_prints_dash_and_rows_are_ordered(self):
        """أول اشتراك ملهوش أجر سابق ⇒ «—»؛ والجدول مرتب بالتاريخ."""
        EmployeeInsuranceEvent.objects.create(
            employee=self.employee,
            action=EmployeeInsuranceEvent.Action.ENROLL,
            event_date=datetime.date(2024, 3, 1),
            insurance_wage_snapshot=Decimal("7000"),
            previous_wage_snapshot=Decimal("0"),
        )
        EmployeeInsuranceEvent.objects.create(
            employee=self.employee,
            action=EmployeeInsuranceEvent.Action.WAGE_CHANGE,
            event_date=datetime.date(2026, 1, 1),
            insurance_wage_snapshot=Decimal("8000"),
            previous_wage_snapshot=Decimal("7000"),
        )
        sheet = employee_lifecycle_sheet(self.employee)
        enroll = next(row for row in sheet["rows"] if row["kind"] == "اشتراك تأميني")
        self.assertEqual(enroll["old"], "—")
        change = next(row for row in sheet["rows"] if row["kind"] == "تعديل أجر تأميني")
        self.assertEqual(change["old"], "7,000.00")
        dated = [row["date"] for row in sheet["rows"] if row["date"]]
        self.assertEqual(dated, sorted(dated))
        for row in sheet["rows"]:
            for key in ("kind", "item", "old", "new", "by", "notes"):
                self.assertNotEqual(str(row[key]).strip(), "", f"خلية فاضية: {key}")

    def test_file_change_row_without_notes_prints_dash(self):
        """صف تغيير في الملف بلا ملاحظات ⇒ «—» في خانة الملاحظات.

        سجل التدقيق لا يحمل ملاحظة لتغيير الوظيفة، فبلا التصفير تظهر خلية
        فاضية في ورقة رسمية تُقرأ كبيانات ناقصة.
        """
        from audit.models import AuditLog

        AuditLog.objects.create(
            company=self.company,
            action=AuditLog.Action.UPDATE,
            resource_type="employee",
            object_id=self.employee.pk,
            details={"changes": [{"field": "position", "old": None, "new": None}]},
        )
        sheet = employee_lifecycle_sheet(self.employee)
        row = next(row for row in sheet["rows"] if row["item"] == "الوظيفة")
        self.assertEqual(row["notes"], "—")
        self.assertEqual(row["kind"], "تغيير في الملف")

    def test_termination_and_dues_appear(self):
        EndOfServiceSettlement.objects.create(
            company=self.company,
            employee=self.employee,
            termination_date=datetime.date(2026, 6, 30),
            reason=EndOfServiceSettlement.Reason.RESIGNATION,
            years_of_service=Decimal("2.33"),
            months_due=Decimal("1.17"),
            salary_snapshot=Decimal("10000"),
            eos_amount=Decimal("11666.67"),
            net_amount=Decimal("11666.67"),
        )
        body = self.client.get(self.url).content.decode()
        self.assertIn("إنهاء خدمة", body)
        self.assertIn("30/06/2026", body)
        self.assertIn("استقالة", body)
