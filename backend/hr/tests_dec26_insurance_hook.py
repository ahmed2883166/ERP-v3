"""هوك الأحداث التأمينية من كارت الموظف + إسناد بنود المرتبات التلقائي.

قرار أحمد (٢٦ ديسمبر ٢٠٢٦):
- الأجر التأميني و«مؤمّن عليه» يُدخلان يدويًا من كارت الموظف، وأي تعديل
  عليهما يسجّل حدثًا تأمينيًا مؤرخًا تلقائيًا — بلا خطوة إضافية على المستخدم.
  وبه يتقسم الشهر عند منتصفه، فيقرأ احتساب شهر قديم الأجر الساري وقتها.
- كل بنود المرتبات النشطة تنزل على كل الموظفين تلقائيًا، والموظف اللي مش
  خاضع لبند يوقفه من عنده هو وحده — ولا ترجعه المزامنة بعدها.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from hr.models import (
    Employee,
    EmployeeComponent,
    EmployeeInsuranceEvent,
    PayrollComponent,
)
from accounting.services import get_account
from hr.services import assign_default_components, insurance_base_for_period
from hr.tests import make_company


def make_employee(company, branch, code, **kwargs):
    employee = Employee.objects.create(
        company=company,
        code=code,
        full_name_ar=f"موظف {code}",
        branch=branch,
        hire_date=kwargs.pop("hire_date", datetime.date(2026, 1, 1)),
        basic_salary=kwargs.pop("basic_salary", Decimal("10000")),
        currency=company.currency,
        **kwargs,
    )
    assign_default_components(employee)
    return employee


@override_settings(TEST_TODAY=datetime.date(2026, 12, 26))
class EmployeeInsuranceHookTests(TestCase):
    """تعديل الأجر التأميني أو العلامة من الكارت = حدث مؤرخ واحد."""

    def setUp(self):
        self.company, self.branch, self.admin, _roles = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)
        self.employee = make_employee(
            self.company,
            self.branch,
            "E-INS-1",
            is_insured=True,
            insurance_wage=Decimal("6000"),
        )

    def patch_employee(self, payload):
        # أجر تأمين أقل من الأساسي يحتاج تأكيدًا صريحًا في الشريحة نفسها.
        return self.client.patch(
            f"/api/hr/employees/{self.employee.pk}/",
            payload,
            format="json",
            HTTP_X_CONFIRM_INSURANCE_BELOW_BASIC="true",
        )

    def test_wage_change_from_card_records_dated_event(self):
        resp = self.patch_employee({"insurance_wage": "12000"})
        self.assertEqual(resp.status_code, 200, resp.content)
        event = EmployeeInsuranceEvent.objects.get(employee=self.employee)
        self.assertEqual(event.action, EmployeeInsuranceEvent.Action.WAGE_CHANGE)
        self.assertEqual(event.event_date, datetime.date(2026, 12, 26))
        self.assertEqual(event.insurance_wage_snapshot, Decimal("12000.0000"))
        self.assertEqual(event.previous_wage_snapshot, Decimal("6000.0000"))
        self.assertEqual(event.created_by, self.admin)
        self.employee.refresh_from_db()
        self.assertEqual(self.employee.insurance_wage, Decimal("12000.0000"))
        self.assertTrue(self.employee.is_insured)

    def test_flag_change_records_enroll_and_terminate(self):
        resp = self.patch_employee({"is_insured": False})
        self.assertEqual(resp.status_code, 200, resp.content)
        terminate = EmployeeInsuranceEvent.objects.get(employee=self.employee)
        self.assertEqual(terminate.action, EmployeeInsuranceEvent.Action.TERMINATE)

        resp = self.patch_employee({"is_insured": True})
        self.assertEqual(resp.status_code, 200, resp.content)
        events = EmployeeInsuranceEvent.objects.filter(employee=self.employee).order_by("id")
        self.assertEqual([event.action for event in events], ["terminate", "enroll"])

    def test_save_without_insurance_change_records_nothing(self):
        resp = self.patch_employee({"phone": "01000000000"})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(EmployeeInsuranceEvent.objects.filter(employee=self.employee).count(), 0)

    def test_wage_edit_on_uninsured_employee_records_nothing_and_keeps_flag(self):
        """تعديل أجر تأميني لغير مؤمّن لا يسجّل اشتراكًا صامتًا.

        حدث `wage_change` في الخدمة يفتح التأمين (`is_insured=True`)؛ تمريره
        من الكارت لموظف غير مؤمّن كان يبدأ خصم تأمينات في المرتب من غير ما
        المستخدم يلمس علامة «مؤمّن عليه».
        """
        uninsured = make_employee(
            self.company,
            self.branch,
            "E-INS-2",
            is_insured=False,
            insurance_wage=Decimal("0"),
        )
        resp = self.client.patch(
            f"/api/hr/employees/{uninsured.pk}/",
            {"insurance_wage": "9000"},
            format="json",
            HTTP_X_CONFIRM_INSURANCE_BELOW_BASIC="true",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        uninsured.refresh_from_db()
        self.assertFalse(uninsured.is_insured)
        self.assertEqual(uninsured.insurance_wage, Decimal("9000.0000"))
        self.assertEqual(EmployeeInsuranceEvent.objects.filter(employee=uninsured).count(), 0)

    def test_old_month_reads_the_wage_in_force_then(self):
        resp = self.patch_employee({"insurance_wage": "12000"})
        self.assertEqual(resp.status_code, 200, resp.content)
        base = insurance_base_for_period(
            self.employee,
            datetime.date(2026, 3, 1),
            datetime.date(2026, 3, 31),
            fallback_wage=Decimal("6000"),
        )
        # الحد الأدنى/الأقصى في الإعدادات قد يرفع أو يخفض، فالمقارنة على
        # أن الشهر القديم لم يرَ أجر ديسمبر الجديد.
        self.assertNotEqual(base, Decimal("12000.0000"))
        self.assertLessEqual(base, Decimal("10000.0000"))

    def test_future_event_survives_a_today_edit(self):
        future = EmployeeInsuranceEvent.objects.create(
            employee=self.employee,
            action=EmployeeInsuranceEvent.Action.SUSPEND,
            event_date=datetime.date(2027, 1, 31),
            insurance_wage_snapshot=Decimal("6000"),
        )
        resp = self.patch_employee({"insurance_wage": "12000"})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(EmployeeInsuranceEvent.objects.filter(pk=future.pk).exists())
        self.employee.refresh_from_db()
        # الحدث المستقبلي لا يقلب الحالة اليوم.
        self.assertTrue(self.employee.is_insured)
        self.assertEqual(self.employee.insurance_wage, Decimal("12000.0000"))


@override_settings(TEST_TODAY=datetime.date(2026, 12, 26))
class PayrollComponentAutoAssignTests(TestCase):
    """كل بند نشط ينزل على الكل تلقائيًا، والإيقاف عند الموظف يبقى."""

    def setUp(self):
        self.company, self.branch, self.admin, _roles = make_company()
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)
        self.housing = PayrollComponent.objects.create(
            company=self.company,
            code="HOUSING",
            name_ar="بدل سكن",
            kind=PayrollComponent.Kind.EARNING,
            method=PayrollComponent.Method.FIXED,
            default_value=Decimal("1500"),
            affects_taxable_base=True,
        )

    def create_employee(self, code):
        body = {
            "code": code,
            "full_name_ar": f"موظف {code}",
            "branch": self.branch.pk,
            "hire_date": "2026-01-01",
            "basic_salary": "25000",
            "currency": self.company.currency.pk,
            "is_insured": True,
            "insurance_wage": "25000",
        }
        resp = self.client.post("/api/hr/employees/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return Employee.objects.get(pk=resp.data["id"])

    def test_new_employee_gets_every_active_component(self):
        employee = self.create_employee("E-AUTO-1")
        codes = set(EmployeeComponent.objects.filter(employee=employee).values_list("component__code", flat=True))
        self.assertIn("HOUSING", codes)
        # البنود القانونية لسه تُسند حسب العلامة، وأنواع المكافآت لا تُسند.
        self.assertTrue({"TAX", "INS-EMP", "INS-EMPR"} <= codes)
        self.assertNotIn("BONUS-EID", codes)

    def test_new_component_applies_to_existing_employees(self):
        employee = self.create_employee("E-AUTO-2")
        resp = self.client.post(
            "/api/hr/payroll-components/",
            {
                "code": "TRANSPORT",
                "name_ar": "بدل انتقال",
                "kind": "earning",
                "method": "fixed",
                "default_value": "800",
                # بند بلا حساب مصروف مرفوض في الـAPI (حتى لا يدخل دورة بلا
                # حساب يُرحَّل عليه)؛ الشاشة تربطه من دليل الحسابات.
                "expense_account": get_account(self.company, "5000").pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertTrue(
            EmployeeComponent.objects.filter(employee=employee, component__code="TRANSPORT").exists(),
            "البند الجديد ما نزلش على الموظف الموجود",
        )

    def test_removed_component_is_not_reassigned(self):
        employee = self.create_employee("E-AUTO-3")
        assignment = EmployeeComponent.objects.get(employee=employee, component=self.housing)
        resp = self.client.patch(f"/api/hr/employee-components/{assignment.pk}/", {"is_active": False}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        assignment.refresh_from_db()
        self.assertFalse(assignment.is_active)
        self.assertIsNotNone(assignment.deactivated_at)

        # فتح قائمة الموظفين يزامن — ولا يرجع البند اللي أوقفه المستخدم.
        resp = self.client.get(f"/api/hr/employees/?company={self.company.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)
        assignment.refresh_from_db()
        self.assertFalse(assignment.is_active)
        self.assertEqual(
            EmployeeComponent.objects.filter(employee=employee, component=self.housing).count(),
            1,
        )

    def test_statutory_component_cannot_be_removed_by_hand(self):
        employee = self.create_employee("E-AUTO-4")
        assignment = EmployeeComponent.objects.get(employee=employee, component__code="TAX")
        resp = self.client.delete(f"/api/hr/employee-components/{assignment.pk}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        assignment.refresh_from_db()
        self.assertTrue(assignment.is_active)
