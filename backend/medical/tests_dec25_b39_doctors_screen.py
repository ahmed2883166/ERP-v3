"""ب39 (بند ٦٥): شاشة أطباء مستقلة — عرض وتعديل الحقول الطبية.

الطبيب موظف HR بعلامة `is_doctor`، ولا جدول أطباء منفصل. المسار كان
قراءة فقط، فالشاشة لم تكن تستطيع تعديل تخصص أو عيادة أو رسوم. هنا يعدّل
`PATCH /api/medical/doctors/{id}/` الحقول الطبية وحدها.
"""

import datetime
from decimal import Decimal

from rest_framework.test import APIClient
from django.test import TestCase

from core.models import User
from core.services import create_company_with_setup
from hr.models import Department, Employee
from medical.models import Patient, Visit
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, seed_default_roles


class DoctorScreenTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="عيادة شاشة الأطباء")
        activate_core_modules(self.company)
        activate_activity(self.company, "medical")
        self.roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.department = Department.objects.create(company=self.company, name_ar="باطنة", code="INT")
        self.doctor = Employee.objects.create(
            company=self.company,
            branch=self.branch,
            code="DOC-1",
            full_name_ar="د. سامي",
            is_doctor=True,
            medical_specialty="باطنة",
            hire_date=datetime.date(2026, 1, 1),
        )
        self.nurse = Employee.objects.create(
            company=self.company,
            branch=self.branch,
            code="EMP-2",
            full_name_ar="ممرض",
            is_doctor=False,
            hire_date=datetime.date(2026, 1, 1),
        )
        self.user = User.objects.create_user(
            username="clinic-admin",
            password="pass12345",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.user, self.roles["admin"], self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_list_returns_only_doctors_with_specialty(self):
        response = self.client.get("/api/medical/doctors/")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        # القائمة مقسّمة صفحات: النتيجة تحت results، والقائمة نفسها بلا صفحة
        # ثانية في هذه الحالة.
        rows = payload["results"] if isinstance(payload, dict) else payload
        self.assertEqual(len(rows), 1, rows)
        self.assertEqual(rows[0]["code"], "DOC-1")
        self.assertEqual(rows[0]["medical_specialty"], "باطنة")

    def test_update_changes_the_medical_fields(self):
        response = self.client.patch(
            f"/api/medical/doctors/{self.doctor.pk}/",
            {"medical_specialty": "قلب", "department": self.department.pk, "consultation_fee": "250.00"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.doctor.refresh_from_db()
        self.assertEqual(self.doctor.medical_specialty, "قلب")
        self.assertEqual(self.doctor.department_id, self.department.pk)
        self.assertEqual(self.doctor.consultation_fee, Decimal("250.00"))

    def test_update_ignores_fields_outside_the_doctor_scope(self):
        response = self.client.patch(
            f"/api/medical/doctors/{self.doctor.pk}/",
            {"full_name_ar": "اسم آخر", "medical_specialty": "قلب"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.doctor.refresh_from_db()
        self.assertEqual(self.doctor.full_name_ar, "د. سامي")
        self.assertEqual(self.doctor.medical_specialty, "قلب")

    def test_employee_without_doctor_flag_is_not_in_the_list(self):
        response = self.client.get(f"/api/medical/doctors/{self.nurse.pk}/")
        self.assertEqual(response.status_code, 404)

    def test_put_is_not_a_route(self):
        # PUT مش مسار في هذه الشاشة: `partial_update` وحده. ترك `UpdateModelMixin`
        # كان يعطي PUT سلوكًا مربكًا (403 لغير المشرف، و200 بلا تغيير للمشرف).
        response = self.client.put(
            f"/api/medical/doctors/{self.doctor.pk}/",
            {"medical_specialty": "قلب"},
            format="json",
        )
        self.assertEqual(response.status_code, 405)


class DoctorPickerScopeTests(TestCase):
    """ب39: الفلترة على قائمة الاختيار وحدها، لا على العرض المحفوظ.

    موظف بلا علامة طبيب ما يظهرش في قائمة اختيار الطبيب، لكن زيارة محفوظة
    قبل التعلّم لازم تفضل تعرض اسم طبيبها — وإلا اختفى طبيب مواعيد قديمة.
    """

    def setUp(self):
        self.company = create_company_with_setup(name="عيادة نطاق الأطباء")
        activate_core_modules(self.company)
        activate_activity(self.company, "medical")
        self.roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.former_doctor = Employee.objects.create(
            company=self.company,
            branch=self.branch,
            code="DOC-OLD",
            full_name_ar="د. قديم",
            is_doctor=False,
            hire_date=datetime.date(2026, 1, 1),
        )
        self.patient = Patient.objects.create(company=self.company, name="مريض")
        self.user = User.objects.create_user(
            username="clinic-admin-2",
            password="pass12345",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.user, self.roles["admin"], self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_employee_without_doctor_flag_is_absent_from_the_picker(self):
        response = self.client.get("/api/medical/doctors/")
        payload = response.json()
        rows = payload["results"] if isinstance(payload, dict) else payload
        self.assertEqual([row["code"] for row in rows], [])

    def test_saved_visit_keeps_its_doctor_name(self):
        visit = Visit.objects.create(
            company=self.company,
            branch=self.branch,
            patient=self.patient,
            doctor=self.former_doctor,
            visit_date=datetime.date(2026, 12, 20),
        )
        response = self.client.get(f"/api/medical/visits/{visit.pk}/")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["doctor_name"], "د. قديم")
