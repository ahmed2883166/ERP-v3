"""عزل الفروع في القطاع الطبي (fix/medical-branch-scope).

مستندات القطاع تخص فرعًا واحدًا: الموعد (فرع طبيبه)، والزيارة،
والروشتة وسطورها، وطلب الفحص، وفاتورة الزيارة وبندها. مستخدم محدود
بفرع لا يقرأ ولا ينشئ ولا يعدّل ولا يحذف ولا يرحّل ولا يعكس مستند فرع
آخر — ولو عرف رقمه — ويبقى عمل الفرع نفسه يعمل.

ملف المريض استثناء مقصود: ملف واحد للشركة كلها (تاريخ طبي واحد لا
يتفرق)، وظهوره لفرع يعني علاقة خدمة (أُنشئ فيه، أو له زيارة فيه، أو
موعد مع طبيب منه)، وملف بلا علاقة بفرعك لا يُقرأ ولا يُعدَّل منه.
"""

import datetime
from decimal import Decimal

from django.utils import timezone

from accounting.services import get_or_create_account
from core.models import Branch, User
from core.services import create_company_with_setup
from hr.models import Employee
from permissions.models import Permission, RolePermission
from permissions.services import assign_role

from .models import (
    LabOrder,
    MedicalInvoiceAdjustment,
    MedicalInvoiceAdjustmentItem,
    Patient,
    Prescription,
    PrescriptionLine,
)
from .services import create_visit, create_visit_invoice, post_visit_invoice
from .tests import MedicalBase

API = "/api/medical"


class MedicalBranchScopeBase(MedicalBase):
    """الفرع أ (الرئيسي) هو نطاق المستخدم، والفرع ب يحمل مستنداته الخاصة."""

    def setUp(self):
        super().setUp()
        self._grant_all_medical_actions()
        self.branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self.doctor2 = Employee.objects.create(
            company=self.company,
            code="DOC-9",
            full_name_ar="د. فرع ثانٍ",
            branch=self.branch2,
            hire_date=timezone.localdate(),
        )
        # دور المحاسب لا يملك core:branch_all: نطاقه فرعه وحده.
        self.user_a = self._branch_user("staff-a", self.branch)
        self.user_b = self._branch_user("staff-b", self.branch2)
        # ملف مريض فُتح في الفرع ب ولا علاقة له بالفرع أ.
        self.patient2 = Patient.objects.create(
            company=self.company,
            created_in_branch=self.branch2,
            name="مريض فرع ثانٍ",
            phone="01000000009",
        )
        self.visit2 = create_visit(
            company=self.company,
            branch=self.branch2,
            patient=self.patient2,
            doctor=self.doctor2,
            visit_date=timezone.localdate(),
        )
        self.prescription2 = Prescription.objects.create(company=self.company, visit=self.visit2)
        self.line2 = PrescriptionLine.objects.create(
            prescription=self.prescription2, medicine_name="دواء خارجي", external=True
        )
        self.lab_order2 = LabOrder.objects.create(
            company=self.company, visit=self.visit2, test_name="تحليل دم", price=Decimal("50")
        )
        self.invoice2 = create_visit_invoice(
            company=self.company,
            branch=self.branch2,
            visit=self.visit2,
            invoice_date=timezone.localdate(),
            examination_fee=Decimal("100"),
        )
        account = get_or_create_account(self.company, "4310")
        self.item2 = MedicalInvoiceAdjustmentItem.objects.create(
            company=self.company,
            patient=self.patient2,
            name="خصم فرع ثانٍ",
            kind=MedicalInvoiceAdjustmentItem.Kind.DEDUCTION,
            value=Decimal("10"),
            account=account,
        )
        self.adjustment2 = MedicalInvoiceAdjustment.objects.create(
            invoice=self.invoice2,
            item=self.item2,
            name="خصم فرع ثانٍ",
            kind=MedicalInvoiceAdjustmentItem.Kind.DEDUCTION,
            amount=Decimal("10"),
            account=account,
        )
        self.client.force_authenticate(user=self.user_a)

    def _grant_all_medical_actions(self):
        """دور المحاسب الافتراضي لم يعد يمنح صلاحيات القطاع الطبي (تقليم 0013).

        تُمنح هنا مرة واحدة لإعداد الملف، حتى يُثبت الاختبار عزل الفرع (404)
        لا غياب الصلاحية (403).
        """
        for permission in Permission.objects.filter(module__code="medical"):
            RolePermission.objects.get_or_create(role=self.roles["accountant"], permission=permission)

    def _branch_user(self, username, branch):
        user = User.objects.create_user(
            username=username,
            password="staff12345",
            role=User.Role.ACCOUNTANT,
            company=self.company,
            branch=branch,
        )
        assign_role(user, self.roles["accountant"], self.company, branch)
        # حذف مستندات القطاع الطبي: الدور الافتراضي بلا حذف، فنمنحه هنا
        # حتى يُثبت الاختبار رفض الفرع (404) لا رفض الصلاحية (403).
        RolePermission.objects.get_or_create(
            role=self.roles["accountant"],
            permission=Permission.objects.get(module__code="medical", action="delete"),
        )
        return user

    def _own_visit(self):
        """زيارة فرع أ لمستخدم فرع أ — المسار السليم الذي يجب أن يبقى يعمل."""
        resp = self.client.post(
            f"{API}/visits/",
            {
                "branch": self.branch.pk,
                "patient": self.patient["id"],
                "doctor": self.doctor.pk,
                "visit_date": self.today,
                "diagnosis": "نزلة برد",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _create_patient(self, name):
        resp = self.client.post(f"{API}/patients/", {"name": name}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data


class PatientVisibilityTests(MedicalBranchScopeBase):
    """ملف واحد للشركة، وظهوره لفرع بحسب علاقته به."""

    def test_patient_known_only_to_other_branch_is_hidden(self):
        resp = self.client.get(f"{API}/patients/")
        self.assertEqual(resp.status_code, 200, resp.content)
        ids = {row["id"] for row in resp.data["results"]}
        self.assertIn(self.patient["id"], ids)
        self.assertNotIn(self.patient2.pk, ids)

    def test_detail_edit_and_delete_of_hidden_patient_denied(self):
        resp = self.client.get(f"{API}/patients/{self.patient2.pk}/")
        self.assertEqual(resp.status_code, 404, resp.content)
        resp = self.client.patch(
            f"{API}/patients/{self.patient2.pk}/", {"allergies": "تعديل من فرع آخر"}, format="json"
        )
        self.assertEqual(resp.status_code, 404, resp.content)
        resp = self.client.delete(f"{API}/patients/{self.patient2.pk}/")
        self.assertEqual(resp.status_code, 404, resp.content)
        self.patient2.refresh_from_db()
        self.assertEqual(self.patient2.allergies, "")

    def test_create_needs_no_branch_and_is_tagged_to_the_opening_branch(self):
        created = self._create_patient("مريض جديد")
        patient = Patient.objects.get(pk=created["id"])
        self.assertEqual(patient.created_in_branch_id, self.branch.pk)
        self.assertEqual(patient.company_id, self.company.pk)

    def test_created_in_branch_cannot_be_set_or_changed(self):
        resp = self.client.post(
            f"{API}/patients/", {"name": "ملف", "created_in_branch": self.branch2.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        resp = self.client.patch(
            f"{API}/patients/{self.patient['id']}/", {"created_in_branch": self.branch2.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(Patient.objects.get(pk=self.patient["id"]).created_in_branch_id, self.branch.pk)

    def test_patient_opened_here_is_hidden_from_another_branch(self):
        created = self._create_patient("مريض فرع أ")
        self.client.force_authenticate(user=self.user_b)
        resp = self.client.get(f"{API}/patients/{created['id']}/")
        self.assertEqual(resp.status_code, 404, resp.content)

    def test_patient_with_visit_here_is_visible_and_editable_here(self):
        # ملف فُتح في الفرع ب وله زيارة في الفرع أ: يظهر لفرع أ ويُعدَّل منه.
        shared = Patient.objects.create(company=self.company, created_in_branch=self.branch2, name="مريض مشترك")
        create_visit(
            company=self.company,
            branch=self.branch,
            patient=shared,
            doctor=self.doctor,
            visit_date=timezone.localdate(),
        )
        resp = self.client.get(f"{API}/patients/")
        ids = {row["id"] for row in resp.data["results"]}
        self.assertIn(shared.pk, ids)
        resp = self.client.patch(f"{API}/patients/{shared.pk}/", {"allergies": "بنسلين"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        shared.refresh_from_db()
        self.assertEqual(shared.allergies, "بنسلين")

    def test_patient_with_appointment_here_is_visible_here(self):
        booked = Patient.objects.create(company=self.company, created_in_branch=self.branch2, name="مريض بموعد")
        resp = self.client.post(
            f"{API}/appointments/",
            {
                "patient": booked.pk,
                "doctor": self.doctor.pk,
                # تاريخ نسبي: M-079 يرفض حجز موعد في يوم ماضٍ، و2026-12-06 صار ماضيًا.
                "appointment_date": (timezone.localdate() + datetime.timedelta(days=3)).strftime("%Y-%m-%dT10:00:00Z"),
                "duration_minutes": "30",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.get(f"{API}/patients/{booked.pk}/")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_unassigned_patient_stays_visible_everywhere(self):
        legacy = Patient.objects.create(company=self.company, name="ملف قديم بلا فرع")
        for user in (self.user_a, self.user_b):
            self.client.force_authenticate(user=user)
            resp = self.client.get(f"{API}/patients/{legacy.pk}/")
            self.assertEqual(resp.status_code, 200, resp.content)

    def test_create_then_book_visit_works_end_to_end(self):
        created = self._create_patient("مريض جديد")
        resp = self.client.post(
            f"{API}/visits/",
            {
                "branch": self.branch.pk,
                "patient": created["id"],
                "doctor": self.doctor.pk,
                "visit_date": self.today,
                "diagnosis": "كشف أول",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.get(f"{API}/visits/{resp.data['id']}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        invoice = self.client.post(
            f"{API}/visits/{resp.data['id']}/create_invoice/", {"examination_fee": "120"}, format="json"
        )
        self.assertEqual(invoice.status_code, 201, invoice.content)
        posted = self.client.post(f"{API}/visit-invoices/{invoice.data['id']}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)


class AppointmentBranchScopeTests(MedicalBranchScopeBase):
    def _appointment(self, **overrides):
        payload = {
            "patient": self.patient["id"],
            "doctor": self.doctor.pk,
            # تاريخ نسبي في المستقبل: M-079 يرفض حجز موعد في يوم ماضٍ،
            # والتاريخ الثابت صار ماضيًا فكان كل حجز جديد يسقط بـ400.
            "appointment_date": (timezone.localdate() + datetime.timedelta(days=3)).strftime("%Y-%m-%dT10:00:00Z"),
            "duration_minutes": "30",
        }
        payload.update(overrides)
        return self.client.post(f"{API}/appointments/", payload, format="json")

    def test_doctor_of_other_branch_denied(self):
        resp = self._appointment(doctor=self.doctor2.pk)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("doctor", resp.data)

    def test_another_branch_patient_can_be_booked_and_becomes_visible(self):
        resp = self._appointment(patient=self.patient2.pk)
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.get(f"{API}/patients/{self.patient2.pk}/")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_same_branch_appointment_still_works(self):
        resp = self._appointment()
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_change_to_other_branch_doctor_denied(self):
        created = self._appointment()
        self.assertEqual(created.status_code, 201, created.content)
        resp = self.client.patch(
            f"{API}/appointments/{created.data['id']}/", {"doctor": self.doctor2.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)


class VisitBranchScopeTests(MedicalBranchScopeBase):
    def _visit(self, **overrides):
        payload = {
            "branch": self.branch.pk,
            "patient": self.patient["id"],
            "doctor": self.doctor.pk,
            "visit_date": self.today,
        }
        payload.update(overrides)
        return self.client.post(f"{API}/visits/", payload, format="json")

    def test_visit_in_other_branch_denied(self):
        resp = self._visit(branch=self.branch2.pk, doctor=self.doctor2.pk)
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_doctor_of_other_branch_denied(self):
        resp = self._visit(doctor=self.doctor2.pk)
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_visit_for_another_branch_patient_makes_the_file_visible(self):
        resp = self._visit(patient=self.patient2.pk)
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.get(f"{API}/patients/{self.patient2.pk}/")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_same_branch_visit_still_works(self):
        visit = self._own_visit()
        self.assertEqual(visit["branch"], self.branch.pk)

    def test_other_branch_visit_detail_and_edit_denied(self):
        resp = self.client.get(f"{API}/visits/{self.visit2.pk}/")
        self.assertEqual(resp.status_code, 404, resp.content)
        resp = self.client.patch(f"{API}/visits/{self.visit2.pk}/", {"diagnosis": "تعديل"}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)


class PrescriptionBranchScopeTests(MedicalBranchScopeBase):
    def test_create_on_other_branch_visit_denied(self):
        resp = self.client.post(f"{API}/prescriptions/", {"visit": self.visit2.pk}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("visit", resp.data)

    def test_list_and_detail_of_other_branch_denied(self):
        resp = self.client.get(f"{API}/prescriptions/")
        self.assertEqual(resp.status_code, 200, resp.content)
        ids = {row["id"] for row in resp.data["results"]}
        self.assertNotIn(self.prescription2.pk, ids)
        resp = self.client.get(f"{API}/prescriptions/{self.prescription2.pk}/")
        self.assertEqual(resp.status_code, 404, resp.content)

    def test_create_on_own_visit_still_works(self):
        visit = self._own_visit()
        resp = self.client.post(f"{API}/prescriptions/", {"visit": visit["id"]}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)


class PrescriptionLineBranchScopeTests(MedicalBranchScopeBase):
    def test_add_line_to_other_branch_prescription_denied(self):
        resp = self.client.post(
            f"{API}/prescription-lines/",
            {"prescription": self.prescription2.pk, "medicine_name": "دواء", "quantity": "1"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("prescription", resp.data)

    def test_edit_and_delete_other_branch_line_denied(self):
        resp = self.client.patch(f"{API}/prescription-lines/{self.line2.pk}/", {"quantity": "5"}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        resp = self.client.delete(f"{API}/prescription-lines/{self.line2.pk}/")
        self.assertEqual(resp.status_code, 404, resp.content)
        self.line2.refresh_from_db()
        self.assertEqual(self.line2.quantity, Decimal("1"))

    def test_add_line_to_own_prescription_still_works(self):
        visit = self._own_visit()
        created = self.client.post(f"{API}/prescriptions/", {"visit": visit["id"]}, format="json")
        self.assertEqual(created.status_code, 201, created.content)
        resp = self.client.post(
            f"{API}/prescription-lines/",
            {"prescription": created.data["id"], "medicine_name": "دواء", "quantity": "2"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)


class LabOrderBranchScopeTests(MedicalBranchScopeBase):
    def test_create_on_other_branch_visit_denied(self):
        resp = self.client.post(
            f"{API}/lab-orders/", {"visit": self.visit2.pk, "test_name": "تحليل", "price": "50"}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("visit", resp.data)

    def test_edit_and_cancel_of_other_branch_order_denied(self):
        resp = self.client.patch(f"{API}/lab-orders/{self.lab_order2.pk}/", {"test_name": "تعديل"}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        resp = self.client.post(f"{API}/lab-orders/{self.lab_order2.pk}/cancel/", {}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        self.lab_order2.refresh_from_db()
        self.assertEqual(self.lab_order2.status, LabOrder.Status.ORDERED)

    def test_create_on_own_visit_still_works(self):
        visit = self._own_visit()
        resp = self.client.post(
            f"{API}/lab-orders/", {"visit": visit["id"], "test_name": "تحليل", "price": "75"}, format="json"
        )
        self.assertEqual(resp.status_code, 201, resp.content)


class InvoiceAdjustmentBranchScopeTests(MedicalBranchScopeBase):
    def test_list_hides_other_branch_adjustments(self):
        resp = self.client.get(f"{API}/invoice-adjustments/")
        self.assertEqual(resp.status_code, 200, resp.content)
        ids = {row["id"] for row in resp.data["results"]}
        self.assertNotIn(self.adjustment2.pk, ids)

    def test_edit_other_branch_adjustment_denied(self):
        resp = self.client.patch(f"{API}/invoice-adjustments/{self.adjustment2.pk}/", {"amount": "1"}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        self.adjustment2.refresh_from_db()
        self.assertEqual(self.adjustment2.amount, Decimal("10"))

    def test_delete_other_branch_adjustment_denied(self):
        resp = self.client.delete(f"{API}/invoice-adjustments/{self.adjustment2.pk}/")
        self.assertEqual(resp.status_code, 404, resp.content)
        self.assertTrue(MedicalInvoiceAdjustment.objects.filter(pk=self.adjustment2.pk).exists())

    def test_adjustment_item_for_hidden_patient_denied(self):
        resp = self.client.post(
            f"{API}/invoice-adjustment-items/",
            {
                "patient": self.patient2.pk,
                "name": "بند مرفوض",
                "kind": "DEDUCTION",
                "value": "5",
                "account": self.item2.account_id,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("patient", resp.data)

    def test_adjustment_item_of_hidden_patient_is_hidden_and_read_only(self):
        resp = self.client.get(f"{API}/invoice-adjustment-items/")
        self.assertEqual(resp.status_code, 200, resp.content)
        ids = {row["id"] for row in resp.data["results"]}
        self.assertNotIn(self.item2.pk, ids)
        resp = self.client.patch(f"{API}/invoice-adjustment-items/{self.item2.pk}/", {"name": "تعديل"}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)


class VisitInvoiceBranchScopeTests(MedicalBranchScopeBase):
    def test_list_and_detail_of_other_branch_denied(self):
        resp = self.client.get(f"{API}/visit-invoices/")
        self.assertEqual(resp.status_code, 200, resp.content)
        ids = {row["id"] for row in resp.data["results"]}
        self.assertNotIn(self.invoice2.pk, ids)
        resp = self.client.get(f"{API}/visit-invoices/{self.invoice2.pk}/")
        self.assertEqual(resp.status_code, 404, resp.content)

    def test_post_of_other_branch_invoice_denied(self):
        resp = self.client.post(f"{API}/visit-invoices/{self.invoice2.pk}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        self.invoice2.refresh_from_db()
        self.assertEqual(self.invoice2.status, "DRAFT")

    def test_reverse_of_other_branch_invoice_denied(self):
        post_visit_invoice(self.invoice2.pk, company=self.company)
        resp = self.client.post(f"{API}/visit-invoices/{self.invoice2.pk}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        self.invoice2.refresh_from_db()
        self.assertEqual(self.invoice2.status, "POSTED")

    def test_same_branch_post_and_reverse_still_work(self):
        visit = self._own_visit()
        created = self.client.post(
            f"{API}/visits/{visit['id']}/create_invoice/", {"examination_fee": "150"}, format="json"
        )
        self.assertEqual(created.status_code, 201, created.content)
        posted = self.client.post(f"{API}/visit-invoices/{created.data['id']}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        reversed_ = self.client.post(f"{API}/visit-invoices/{created.data['id']}/reverse/", {}, format="json")
        self.assertEqual(reversed_.status_code, 200, reversed_.content)
        self.assertEqual(reversed_.data["status"], "REVERSED")


class OtherCompanyBranchScopeTests(MedicalBranchScopeBase):
    """شركة أخرى: لا تُقرأ مستنداتها ولا تُرحّل ولا تُعكس من هذه الشركة."""

    def setUp(self):
        super().setUp()
        other = create_company_with_setup(name="شركة أخرى", currency_code="EGP", country="EG")
        other_branch = other.branches.filter(is_main=True).first()
        other_doctor = Employee.objects.create(
            company=other,
            code="DOC-X",
            full_name_ar="د. شركة أخرى",
            branch=other_branch,
            hire_date=timezone.localdate(),
        )
        self.foreign_patient = Patient.objects.create(
            company=other, created_in_branch=other_branch, name="مريض شركة أخرى"
        )
        foreign_visit = create_visit(
            company=other,
            branch=other_branch,
            patient=self.foreign_patient,
            doctor=other_doctor,
            visit_date=timezone.localdate(),
        )
        self.foreign_invoice = create_visit_invoice(
            company=other,
            branch=other_branch,
            visit=foreign_visit,
            invoice_date=timezone.localdate(),
            examination_fee=Decimal("100"),
        )

    def test_foreign_patient_denied_on_list_and_detail(self):
        resp = self.client.get(f"{API}/patients/")
        ids = {row["id"] for row in resp.data["results"]}
        self.assertNotIn(self.foreign_patient.pk, ids)
        resp = self.client.get(f"{API}/patients/{self.foreign_patient.pk}/")
        self.assertEqual(resp.status_code, 404, resp.content)
        resp = self.client.patch(f"{API}/patients/{self.foreign_patient.pk}/", {"phone": "1"}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)

    def test_own_patient_create_stays_in_own_company(self):
        resp = self.client.post(f"{API}/patients/", {"name": "مريض فرعنا"}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        patient = Patient.objects.get(pk=resp.data["id"])
        self.assertEqual(patient.company_id, self.company.pk)
        self.assertEqual(patient.created_in_branch_id, self.branch.pk)

    def test_foreign_invoice_denied_on_detail_post_reverse(self):
        resp = self.client.get(f"{API}/visit-invoices/{self.foreign_invoice.pk}/")
        self.assertEqual(resp.status_code, 404, resp.content)
        resp = self.client.post(f"{API}/visit-invoices/{self.foreign_invoice.pk}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        resp = self.client.post(f"{API}/visit-invoices/{self.foreign_invoice.pk}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 404, resp.content)
        self.foreign_invoice.refresh_from_db()
        self.assertEqual(self.foreign_invoice.status, "DRAFT")


class BranchAllManagerScopeTests(MedicalBranchScopeBase):
    """مدير الشركة (branch:all) يعمل على الفروع كلها كما كان — لا انحدار."""

    def test_manager_sees_and_creates_across_branches(self):
        self.client.force_authenticate(user=self.user)
        resp = self.client.post(
            f"{API}/visits/",
            {
                "branch": self.branch2.pk,
                "patient": self.patient2.pk,
                "doctor": self.doctor2.pk,
                "visit_date": self.today,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        # القراءة بلا اختيار صريح تبقى على فرع المستخدم كما في بقية
        # القطاع، و«كل الفروع» صراحةً في الترويسة تعرض الفروع كلها.
        resp = self.client.get(f"{API}/patients/")
        ids = {row["id"] for row in resp.data["results"]}
        self.assertNotIn(self.patient2.pk, ids)
        resp = self.client.get(f"{API}/patients/", HTTP_X_BRANCH="all")
        ids = {row["id"] for row in resp.data["results"]}
        self.assertIn(self.patient2.pk, ids)
