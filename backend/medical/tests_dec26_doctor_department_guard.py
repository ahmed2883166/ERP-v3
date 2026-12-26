"""تعديل بيانات الطبيب: قسم من شركة أخرى كان يُقبل.

`DoctorUpdateSerializer` (تعديل الطبيب على سجل الموظف) كان `ModelSerializer`
بلا تضييق شركة، و`department` حقل قابل للكتابة يشير إلى `Department`
(`CompanyScopedModel`). فالـviewset يصفي الطبيب نفسه بالشركة والفرع، لكن
معرّف قسم من شركة أخرى كان يمرّ ويُحفظ على سجل الموظف.

الاختبار على مستوى الطلب الحقيقي: مستخدم شركة أ + قسم شركة ب ⇒ رفض على
`department`، وقسم شركته ⇒ مرور.
"""

from django.test import TestCase
from django.utils import timezone
from rest_framework.parsers import JSONParser
from rest_framework.request import Request as DRFRequest
from rest_framework.test import APIRequestFactory

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from hr.models import Department, Employee
from medical.serializers import DoctorUpdateSerializer
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, seed_default_roles


def _company(username):
    company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "medical")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username=username, password="x", role=User.Role.ADMIN, company=company, branch=branch
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


def _request(user, data):
    raw = APIRequestFactory().patch("/api/medical/doctors/1/", data, format="json")
    raw.user = user
    request = DRFRequest(raw, parsers=[JSONParser()])
    request._user = user
    return request


class DoctorUpdateCompanyGuardTests(TestCase):
    def setUp(self):
        self.company_a, self.branch_a, self.user_a = _company("med-a")
        self.company_b, self.branch_b, self.user_b = _company("med-b")
        self.doctor = Employee.objects.create(
            company=self.company_a,
            code="DOC-A",
            full_name_ar="د. أحمد",
            branch=self.branch_a,
            hire_date=timezone.localdate(),
            is_doctor=True,
        )
        self.department_a = Department.objects.create(company=self.company_a, code="DEP-A", name_ar="باطنة")
        self.department_b = Department.objects.create(company=self.company_b, code="DEP-B", name_ar="أطفال")

    def _serializer(self, department):
        data = {"department": department.pk, "phone": "01000000000"}
        return DoctorUpdateSerializer(
            self.doctor, data=data, partial=True, context={"request": _request(self.user_a, data)}
        )

    def test_department_of_another_company_is_rejected(self):
        serializer = self._serializer(self.department_b)

        self.assertFalse(serializer.is_valid())
        self.assertIn("department", serializer.errors)

    def test_own_department_passes(self):
        serializer = self._serializer(self.department_a)

        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_unknown_extra_field_does_not_break_the_screen(self):
        """جسم الشاشة قد يحمل حقولًا زائدة — التضييق لا يرفضها."""
        data = {"department": self.department_a.pk, "phone": "01000000000", "screen_only_field": "x"}
        serializer = DoctorUpdateSerializer(
            self.doctor, data=data, partial=True, context={"request": _request(self.user_a, data)}
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_nothing_is_saved_for_the_other_company_department(self):
        serializer = self._serializer(self.department_b)
        serializer.is_valid()

        self.doctor.refresh_from_db()
        self.assertIsNone(self.doctor.department_id)
