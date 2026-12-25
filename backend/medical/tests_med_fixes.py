"""إيراد زيارات اليوم الفعلي + منع حجزين متزامنين لنفس الطبيب (M5)."""

import datetime
import threading
from decimal import Decimal

from django.db import connection
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from accounting.services import get_account
from core.clock import today as clock_today
from hr.models import Employee
from reports.services import dashboard_summary

from .models import Appointment, MedicalInvoiceAdjustmentItem, Patient
from .tests import MedicalBase, make_company


class TodayVisitRevenueTests(MedicalBase):
    def test_visit_revenue_excludes_tax_and_adjustments(self):
        patient = Patient.objects.get(pk=self.patient["id"])
        MedicalInvoiceAdjustmentItem.objects.create(
            company=self.company,
            patient=patient,
            name="إضافة",
            kind="ADDITION",
            calc_type="FIXED",
            value=Decimal("500"),
            account=get_account(self.company, "4200"),
            tax_rate=Decimal("14"),
            apply_by_default=True,
        )
        MedicalInvoiceAdjustmentItem.objects.create(
            company=self.company,
            patient=patient,
            name="خصم",
            kind="DEDUCTION",
            calc_type="PERCENT",
            value=Decimal("2"),
            account=get_account(self.company, "6100"),
            tax_rate=Decimal("14"),
            apply_by_default=True,
        )
        visit = self._make_visit()
        resp = self.client.post(
            f"/api/medical/visits/{visit['id']}/create_invoice/",
            {"examination_fee": "10000", "invoice_date": self.today},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        # إجمالي الفاتورة 10342 = إيراد 10000 + صافي بنود 300 + ضريبة 42.
        self.assertEqual(Decimal(resp.data["total_amount"]), Decimal("10342.00"))
        resp = self.client.post(f"/api/medical/visit-invoices/{resp.data['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        summary = dashboard_summary(self.company)
        self.assertEqual(Decimal(summary["medical_today"]["visit_revenue"]), Decimal("10000.00"))


@override_settings(TEST_TODAY=datetime.date(2026, 12, 5))  # الموعد المثبَّت في التست 2026-12-05
class ConcurrentAppointmentTests(TransactionTestCase):
    serialized_rollback = True

    def setUp(self):
        self.company, self.branch, self.user, self.roles = make_company()
        self.doctor = Employee.objects.create(
            company=self.company,
            code="DOC-1",
            full_name_ar="د. أحمد علي",
            branch=self.branch,
            hire_date=clock_today(),
        )
        self.patient = Patient.objects.create(company=self.company, name="محمد أحمد")

    def test_two_concurrent_overlapping_bookings_only_one_wins(self):
        barrier = threading.Barrier(2)
        results = []

        def worker():
            client = APIClient()
            client.force_authenticate(user=self.user)
            try:
                barrier.wait(timeout=10)
                resp = client.post(
                    "/api/medical/appointments/",
                    {
                        "patient": self.patient.pk,
                        "doctor": self.doctor.pk,
                        # موعد نسبي في المستقبل القريب: تاريخ مثبت صار ماضيًا فرفض
                        # الخادم الطلبين قبل أن يصل الاختبار إلى التزامن أصلًا.
                        "appointment_date": (timezone.now() + timezone.timedelta(days=7)).isoformat(),
                        "duration_minutes": "30",
                    },
                    format="json",
                )
                results.append(resp.status_code)
            except Exception as exc:  # noqa: BLE001 - نتيجة الاختبار
                results.append(str(exc))
            finally:
                connection.close()

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
        self.assertEqual(sorted(results, key=str), [201, 400], results)
        self.assertEqual(
            Appointment.objects.filter(company=self.company, doctor=self.doctor).count(),
            1,
        )


class BranchIsolationListTests(MedicalBase):
    def test_lists_filtered_by_doctor_and_visit_branch(self):
        from core.models import Branch

        from .models import LabOrder, Prescription, PrescriptionLine, Visit

        branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        doctor2 = Employee.objects.create(
            company=self.company,
            code="DOC-9",
            full_name_ar="د. فرع ثانٍ",
            branch=branch2,
            hire_date=timezone.localdate(),
        )
        patient = Patient.objects.get(pk=self.patient["id"])
        appt2 = Appointment.objects.create(
            company=self.company,
            patient=patient,
            doctor=doctor2,
            appointment_date=timezone.now(),
        )
        visit2 = Visit.objects.create(
            company=self.company,
            branch=branch2,
            patient=patient,
            doctor=doctor2,
            visit_date=timezone.localdate(),
        )
        rx2 = Prescription.objects.create(company=self.company, visit=visit2)
        line2 = PrescriptionLine.objects.create(prescription=rx2, medicine_name="دواء", external=True)
        lab2 = LabOrder.objects.create(company=self.company, visit=visit2, test_name="تحليل")

        for path, hidden_id in (
            ("/api/medical/appointments/", appt2.pk),
            ("/api/medical/prescriptions/", rx2.pk),
            ("/api/medical/prescription-lines/", line2.pk),
            ("/api/medical/lab-orders/", lab2.pk),
        ):
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 200, resp.content)
            rows = resp.data["results"] if isinstance(resp.data, dict) else resp.data
            self.assertNotIn(hidden_id, [row["id"] for row in rows], path)
            detail = self.client.get(f"{path}{hidden_id}/")
            self.assertEqual(detail.status_code, 404, (path, detail.content))


class LabOrderGuardTests(MedicalBase):
    def test_visit_immutable_financial_frozen_and_no_new_after_invoice(self):
        from .models import LabOrder, Visit

        visit = self._make_visit()
        resp = self.client.post(
            "/api/medical/lab-orders/",
            {"visit": visit["id"], "kind": "LAB", "test_name": "صورة دم", "price": "200"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        order_id = resp.data["id"]
        other_visit = self._make_visit()
        resp = self.client.patch(f"/api/medical/lab-orders/{order_id}/", {"visit": other_visit["id"]}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        # قبل النتيجة: تعديل السعر مسموح.
        resp = self.client.patch(f"/api/medical/lab-orders/{order_id}/", {"price": "250"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(
            f"/api/medical/lab-orders/{order_id}/record_result/", {"result_text": "طبيعي"}, format="json"
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        # بعد النتيجة: السعر والنوع والاسم مجمدة.
        for payload in ({"price": "300"}, {"kind": "RADIOLOGY"}, {"test_name": "أشعة"}):
            resp = self.client.patch(f"/api/medical/lab-orders/{order_id}/", payload, format="json")
            self.assertEqual(resp.status_code, 400, (payload, resp.content))
        self.assertEqual(LabOrder.objects.get(pk=order_id).price, Decimal("250.00"))
        # فوترة الزيارة مرة واحدة بسطر فحص واحد، ولا طلبات جديدة بعدها.
        resp = self.client.post(
            f"/api/medical/visits/{visit['id']}/create_invoice/",
            {"examination_fee": "100", "invoice_date": self.today},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        lab_lines = [line for line in resp.data["lines"] if line["kind"] == "LAB"]
        self.assertEqual(len(lab_lines), 1)
        self.assertEqual(Decimal(lab_lines[0]["amount"]), Decimal("250.00"))
        resp = self.client.post(
            "/api/medical/lab-orders/",
            {"visit": visit["id"], "kind": "LAB", "test_name": "جديد", "price": "50"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(Visit.objects.get(pk=visit["id"]).lab_orders.count(), 1)


class DisputeClaimAtomicApiTests(TransactionTestCase):
    """منازعة المطالبة عبر API خارج معاملة TestCase (atomic حقيقي)."""

    serialized_rollback = True

    def test_dispute_via_api(self):
        from .models import InsuranceClaim, Visit, VisitInvoice

        company, branch, user, _ = make_company()
        doctor = Employee.objects.create(
            company=company, code="DOC-1", full_name_ar="د. أحمد", branch=branch, hire_date=timezone.localdate()
        )
        patient = Patient.objects.create(company=company, name="محمد")
        visit = Visit.objects.create(
            company=company, branch=branch, patient=patient, doctor=doctor, visit_date=timezone.localdate()
        )
        invoice = VisitInvoice.objects.create(
            company=company, branch=branch, visit=visit, invoice_date=timezone.localdate(), status="POSTED"
        )
        claim = InsuranceClaim.objects.create(
            company=company, invoice=invoice, claimed_amount=Decimal("385"), status=InsuranceClaim.Status.REJECTED
        )
        client = APIClient()
        client.force_authenticate(user=user)
        resp = client.post(
            f"/api/medical/insurance-claims/{claim.pk}/dispute/",
            {"decision_notes": "اعتراض"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "DISPUTED")
        claim.refresh_from_db()
        self.assertEqual(claim.status, InsuranceClaim.Status.DISPUTED)
        self.assertEqual(claim.decision_notes, "اعتراض")


class UninvoicedVisitClosingBlockerTests(MedicalBase):
    def test_executed_uninvoiced_visit_blocks_year_close_with_detail(self):
        from accounting.closing import pre_close_check
        from core.services import create_fiscal_year

        from .models import LabOrder

        visit = self._make_visit()
        resp = self.client.post(
            "/api/medical/lab-orders/",
            {"visit": visit["id"], "kind": "LAB", "test_name": "صورة دم", "price": "200"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.client.post(
            f"/api/medical/lab-orders/{resp.data['id']}/record_result/", {"result_text": "x"}, format="json"
        )
        year = create_fiscal_year(self.company, timezone.localdate().year)
        blockers = pre_close_check(self.company, year)
        kinds = {b["kind"]: b for b in blockers}
        self.assertIn("uninvoiced_visits", kinds)
        item = kinds["uninvoiced_visits"]["items"][0]
        self.assertEqual(item["label"], visit["number"])
        self.assertIn(self.branch.name, item["detail"])
        self.assertIn("صورة دم: 200", item["detail"])
        self.assertIn("200", item["detail"])
        self.assertEqual(LabOrder.objects.count(), 1)


class ClaimBranchAndCancelledVisitTests(MedicalBase):
    def test_claim_hidden_other_branch_and_lab_on_cancelled_visit_refused(self):
        from core.models import Branch

        from .models import InsuranceClaim, Visit, VisitInvoice

        branch2 = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        patient = Patient.objects.get(pk=self.patient["id"])
        visit2 = Visit.objects.create(
            company=self.company,
            branch=branch2,
            patient=patient,
            doctor=self.doctor2,
            visit_date=timezone.localdate(),
        )
        invoice2 = VisitInvoice.objects.create(
            company=self.company, branch=branch2, visit=visit2, invoice_date=timezone.localdate(), status="POSTED"
        )
        claim = InsuranceClaim.objects.create(company=self.company, invoice=invoice2, claimed_amount=Decimal("100"))
        resp = self.client.get("/api/medical/insurance-claims/")
        self.assertEqual(resp.status_code, 200, resp.content)
        rows = resp.data["results"] if isinstance(resp.data, dict) else resp.data
        self.assertNotIn(claim.pk, [row["id"] for row in rows])
        self.assertEqual(self.client.get(f"/api/medical/insurance-claims/{claim.pk}/").status_code, 404)

        visit = self._make_visit()
        resp = self.client.post(f"/api/medical/visits/{visit['id']}/cancel/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(
            "/api/medical/lab-orders/",
            {"visit": visit["id"], "kind": "LAB", "test_name": "تحليل", "price": "50"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)


class OpenClaimClosingTests(MedicalBase):
    def test_open_insurance_claim_does_not_block_year_close(self):
        from accounting.closing import pre_close_check
        from core.services import create_fiscal_year

        from .models import InsuranceClaim, Visit, VisitInvoice

        patient = Patient.objects.get(pk=self.patient["id"])
        visit = Visit.objects.create(
            company=self.company,
            branch=self.branch,
            patient=patient,
            doctor=self.doctor,
            visit_date=timezone.localdate(),
            status=Visit.Status.BILLED,
        )
        invoice = VisitInvoice.objects.create(
            company=self.company,
            branch=self.branch,
            visit=visit,
            invoice_date=timezone.localdate(),
            status=VisitInvoice.Status.POSTED,
        )
        InsuranceClaim.objects.create(
            company=self.company,
            invoice=invoice,
            claimed_amount=Decimal("100"),
            status=InsuranceClaim.Status.SUBMITTED,
        )
        year = create_fiscal_year(self.company, timezone.localdate().year)
        kinds = {b["kind"] for b in pre_close_check(self.company, year)}
        self.assertNotIn("insurance_claims", kinds)
        self.assertNotIn("uninvoiced_visits", kinds)
