"""حارس: مستندات الطبي تُصفّى بحقل الشركة على المستند نفسه لا عبر الزيارة.

`LabOrderViewSet` و`PrescriptionViewSet` كانا يفلتران بـ`visit__company`
بينما لكل من `LabOrder` و`Prescription` حقل `company` مباشر. التطابق قائم
اليوم لأن السيريالايزر يقيّد الزيارة بشركة المستخدم
(`CompanyScopedRelatedFieldsMixin`)، لكنه عزل بالتبعية لا بالمستند: صف
تنفصل فيه الشركتان (تصحيح يدوي، استرجاع نسخة، أو مسار كتابة جديد) كان
يختفي من شركته ويظهر لشركة الزيارة.

الاختبار يثبت الأمرين: الإنشاء يحفظ شركة المستند = شركة الزيارة، ولو
انفصلتا فالقائمة تتبع شركة المستند.
"""

from decimal import Decimal

from django.utils import timezone
from rest_framework.test import APIClient

from accounting.services import seed_default_chart
from core.models import User
from core.services import create_company_with_setup
from core.testing import unique_company_name
from modules.services import activate_activity, activate_core_modules
from permissions.services import assign_role, seed_default_roles

from . import tests_branch_scope as base
from .models import LabOrder, Patient, Prescription
from .services import create_visit


def _second_company():
    company = create_company_with_setup(name=unique_company_name())
    seed_default_chart(company)
    activate_core_modules(company)
    activate_activity(company, "medical")
    roles = seed_default_roles(company)
    branch = company.branches.filter(is_main=True).first()
    user = User.objects.create_user(
        username="med-other-admin",
        password="x",
        role=User.Role.ADMIN,
        company=company,
        branch=branch,
    )
    assign_role(user, roles["admin"], company, branch)
    return company, branch, user


class MedicalCompanyFieldGuardTests(base.MedicalBranchScopeBase):
    """نفس إعداد عزل الفروع (شركة، فرعان، زيارة وروشتة وطلب فحص في الفرع ب)."""

    def setUp(self):
        super().setUp()
        # مستخدم فرع الزيارة (الفرع ب) — صلاحيات الطبي ممنوحة في إعداد الملف
        self.client_b = APIClient()
        self.client_b.force_authenticate(self.user_b)

    @staticmethod
    def _rows(body):
        return body["results"] if isinstance(body, dict) and "results" in body else body

    def test_created_documents_carry_the_visit_company(self):
        patient = Patient.objects.create(
            company=self.company, created_in_branch=self.branch2, name="مريض جديد", phone="01000000011"
        )
        visit = create_visit(
            company=self.company,
            branch=self.branch2,
            patient=patient,
            doctor=self.doctor2,
            visit_date=timezone.localdate(),
        )

        res = self.client_b.post(
            "/api/medical/lab-orders/",
            {"visit": visit.pk, "kind": "LAB", "test_name": "تحليل سكر", "price": "75.00"},
            format="json",
        )

        self.assertEqual(res.status_code, 201, res.content[:400])
        row = LabOrder.objects.get(pk=res.json()["id"])
        self.assertEqual(row.company_id, row.visit.company_id)
        self.assertEqual(row.company_id, self.company.pk)

    def test_list_follows_the_document_company_when_it_diverges(self):
        other_company, _other_branch, other_user = _second_company()
        # حالة شاذة متعمدة: المستندان لزيارة الشركة الأولى وشركتهما شركة أخرى
        # (تصحيح يدوي أو استرجاع نسخة). القائمة تتبع شركة المستند.
        LabOrder.objects.filter(pk=self.lab_order2.pk).update(company=other_company)
        Prescription.objects.filter(pk=self.prescription2.pk).update(company=other_company)

        own = self.client_b.get("/api/medical/lab-orders/")
        self.assertEqual(own.status_code, 200, own.content[:400])
        self.assertNotIn(self.lab_order2.pk, {row["id"] for row in self._rows(own.json())})
        own_rx = self.client_b.get("/api/medical/prescriptions/")
        self.assertEqual(own_rx.status_code, 200, own_rx.content[:400])
        self.assertNotIn(self.prescription2.pk, {row["id"] for row in self._rows(own_rx.json())})

        other = APIClient()
        other.force_authenticate(other_user)
        seen = other.get("/api/medical/lab-orders/", {"branch": "all"})
        self.assertEqual(seen.status_code, 200, seen.content[:400])
        self.assertIn(self.lab_order2.pk, {row["id"] for row in self._rows(seen.json())})
        seen_rx = other.get("/api/medical/prescriptions/", {"branch": "all"})
        self.assertEqual(seen_rx.status_code, 200, seen_rx.content[:400])
        self.assertIn(self.prescription2.pk, {row["id"] for row in self._rows(seen_rx.json())})

    def test_normal_rows_still_list_for_their_company(self):
        res = self.client_b.get("/api/medical/lab-orders/")

        self.assertEqual(res.status_code, 200, res.content[:400])
        self.assertIn(self.lab_order2.pk, {row["id"] for row in self._rows(res.json())})
        self.assertEqual(self.lab_order2.company_id, self.company.pk)
        self.assertEqual(Decimal(self.lab_order2.price), Decimal("50"))
