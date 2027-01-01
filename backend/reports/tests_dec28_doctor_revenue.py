"""تقرير إيراد الأطباء: زيارات وكشف وإيراد وحصة كل طبيب من بيانات الموديول الطبي."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from core.test_support import open_rollover_periods
from core.models import User
from core.services import create_company_with_setup
from hr.models import Employee
from medical.models import Patient, Visit, VisitInvoice
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, seed_default_roles


class DoctorRevenueTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name="عيادة إيراد الأطباء", currency_code="EGP", country="EG")
        # عبور رأس السنة: قيود ٢٠٢٦ تحتاج فترتها مفتوحة (إعداد اختبارات فقط).
        open_rollover_periods(self.company)
        activate_core_modules(self.company)
        activate_activity(self.company, "medical")
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.doctor = Employee.objects.create(
            company=self.company,
            branch=self.branch,
            code="DOC-1",
            full_name_ar="د. سامي",
            is_doctor=True,
            medical_specialty="باطنة",
            consultation_fee=Decimal("200"),
            doctor_share_pct=Decimal("40"),
            hire_date=datetime.date(2026, 1, 1),
        )
        self.idle = Employee.objects.create(
            company=self.company,
            branch=self.branch,
            code="DOC-2",
            full_name_ar="د. هدى",
            is_doctor=True,
            hire_date=datetime.date(2026, 1, 1),
        )
        self.patient = Patient.objects.create(company=self.company, name="مريض")
        self.user = User.objects.create_user(
            username="clinic-admin",
            password="pass12345",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _visit(self, day, doctor=None, status=Visit.Status.BILLED, exam="200", total="200"):
        visit = Visit.objects.create(
            company=self.company,
            branch=self.branch,
            patient=self.patient,
            doctor=doctor or self.doctor,
            visit_date=day,
            status=status,
        )
        if exam is not None:
            VisitInvoice.objects.create(
                company=self.company,
                branch=self.branch,
                visit=visit,
                invoice_date=day,
                examination_fee=Decimal(exam),
                total_amount=Decimal(total),
                patient_share=Decimal(total),
                status=VisitInvoice.Status.POSTED,
            )
        return visit

    def _report(self, **params):
        query = {"company": self.company.pk, "date_from": "2026-12-01", "date_to": "2026-12-31"}
        query.update(params)
        response = self.client.get("/api/reports/doctor-revenue/", query)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def test_row_per_doctor_with_visits_exam_and_share(self):
        self._visit(datetime.date(2026, 12, 3), exam="200", total="250")
        self._visit(datetime.date(2026, 12, 10), exam="300", total="300")

        payload = self._report()

        row = next(item for item in payload["rows"] if item["doctor_code"] == "DOC-1")
        self.assertEqual(row["visits"], 2)
        self.assertEqual(Decimal(row["examination_total"]), Decimal("500"))
        self.assertEqual(Decimal(row["revenue"]), Decimal("550"))
        self.assertEqual(Decimal(row["share_amount"]), Decimal("200"))
        self.assertEqual(payload["totals"]["visits"], 2)
        self.assertEqual(Decimal(payload["totals"]["revenue"]), Decimal("550"))

    def test_doctor_without_visits_is_shown_with_zeros(self):
        self._visit(datetime.date(2026, 12, 3))

        payload = self._report()

        idle = next(item for item in payload["rows"] if item["doctor_code"] == "DOC-2")
        self.assertEqual(idle["visits"], 0)
        self.assertEqual(Decimal(idle["revenue"]), Decimal("0"))

    def test_cancelled_visits_and_draft_invoices_are_excluded(self):
        self._visit(datetime.date(2026, 12, 5), status=Visit.Status.CANCELLED)
        draft = self._visit(datetime.date(2026, 12, 6), exam=None)
        VisitInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            visit=draft,
            invoice_date=datetime.date(2026, 12, 6),
            examination_fee=Decimal("900"),
            total_amount=Decimal("900"),
            status=VisitInvoice.Status.DRAFT,
        )

        payload = self._report()

        row = next(item for item in payload["rows"] if item["doctor_code"] == "DOC-1")
        self.assertEqual(row["visits"], 0)
        self.assertEqual(Decimal(row["revenue"]), Decimal("0"))

    def test_doctor_filter_returns_one_row(self):
        self._visit(datetime.date(2026, 12, 7))

        payload = self._report(doctor=self.doctor.pk)

        self.assertEqual([row["doctor_code"] for row in payload["rows"]], ["DOC-1"])

    def test_employee_without_doctor_flag_is_not_in_the_report(self):
        Employee.objects.create(
            company=self.company,
            branch=self.branch,
            code="EMP-9",
            full_name_ar="ممرض",
            is_doctor=False,
            hire_date=datetime.date(2026, 1, 1),
        )

        payload = self._report()

        self.assertNotIn("EMP-9", [row["doctor_code"] for row in payload["rows"]])
