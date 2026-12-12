"""fixes29 wave6 — medical: زيارة أُلغيت بعد إنشاء فاتورتها المسودة لا تُرحَّل،
وإلغاء زيارة لها فاتورة غير معكوسة مرفوض."""

from .tests import MedicalBase


class CancelledVisitInvoiceTests(MedicalBase):
    def test_posting_the_invoice_of_a_cancelled_visit_is_refused(self):
        visit = self._make_visit()
        invoice = self._make_invoice(visit["id"])
        # الحالة تُنشأ مباشرة في القاعدة: مسار الإلغاء بقى يرفض وجود فاتورة
        # غير معكوسة، لكن الصفوف التي أُنشئت قبل هذا الحارس موجودة فعلًا.
        from .models import Visit

        Visit.objects.filter(pk=visit["id"]).update(status=Visit.Status.CANCELLED)
        resp = self.client.post(f"/api/medical/visit-invoices/{invoice['id']}/post/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("ملغاة", str(resp.data))
        from .models import Visit, VisitInvoice

        self.assertEqual(Visit.objects.get(pk=visit["id"]).status, Visit.Status.CANCELLED)
        self.assertEqual(VisitInvoice.objects.get(pk=invoice["id"]).status, VisitInvoice.Status.DRAFT)

    def test_cancelling_a_visit_with_an_unreversed_invoice_is_refused(self):
        visit = self._make_visit()
        self._make_invoice(visit["id"])
        resp = self.client.post(f"/api/medical/visits/{visit['id']}/cancel/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("فاتورة", str(resp.data))
        from .models import Visit

        self.assertNotEqual(Visit.objects.get(pk=visit["id"]).status, Visit.Status.CANCELLED)

    def test_cancelling_a_visit_after_reversing_its_invoice_is_allowed(self):
        visit = self._make_visit()
        invoice = self._make_invoice(visit["id"])
        self._post_invoice(invoice["id"])
        resp = self.client.post(f"/api/medical/visit-invoices/{invoice['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(f"/api/medical/visits/{visit['id']}/cancel/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)


class InvoiceAdjustmentCreateTests(MedicalBase):
    def test_creating_an_invoice_adjustment_returns_400_not_500(self):
        visit = self._make_visit()
        invoice = self._make_invoice(visit["id"])
        resp = self.client.post(
            "/api/medical/invoice-adjustments/",
            {"invoice": invoice["id"], "amount": "50"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("adjustments", str(resp.json()["detail"]))
        from .models import MedicalInvoiceAdjustment

        self.assertFalse(MedicalInvoiceAdjustment.objects.filter(invoice_id=invoice["id"]).exists())


class ExaminationFeeValidationTests(MedicalBase):
    def test_non_numeric_and_non_finite_fees_are_400(self):
        visit = self._make_visit()
        for raw in ("abc", "NaN", "Infinity", "-Infinity"):
            resp = self.client.post(
                f"/api/medical/visits/{visit['id']}/create_invoice/",
                {"examination_fee": raw, "invoice_date": self.today},
                format="json",
            )
            self.assertEqual(resp.status_code, 400, (raw, resp.content))


class PrescriptionLineVisitGuardTests(MedicalBase):
    def test_adding_a_line_to_the_prescription_of_a_cancelled_visit_is_refused(self):
        product = self._make_product()
        visit = self._make_visit()
        rx = self._make_prescription(visit["id"], product)
        from .models import Visit

        Visit.objects.filter(pk=visit["id"]).update(status=Visit.Status.CANCELLED)
        resp = self.client.post(
            "/api/medical/prescription-lines/",
            {"prescription": rx["id"], "product": product.pk, "dosage": "قرص", "duration": "يوم", "quantity": "1"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("ملغاة", str(resp.content, "utf-8"))

    def test_moving_a_line_to_a_dispensed_prescription_is_refused(self):
        product = self._make_product()
        visit = self._make_visit()
        rx = self._make_prescription(visit["id"], product)
        other_visit = self._make_visit()
        other_rx = self._make_prescription(other_visit["id"], product)
        self._dispense(other_rx["id"])
        line_id = rx["lines"][0]["id"]
        resp = self.client.patch(
            f"/api/medical/prescription-lines/{line_id}/", {"prescription": other_rx["id"]}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مسودة", str(resp.content, "utf-8"))


class LabResultAfterInvoicingTests(MedicalBase):
    def test_recording_a_result_after_invoicing_is_refused(self):
        visit = self._make_visit()
        order = self._make_lab(visit["id"])
        self._make_invoice(visit["id"])
        resp = self.client.post(
            f"/api/medical/lab-orders/{order['id']}/record_result/", {"result_text": "طبيعي"}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("مفوترة", str(resp.content, "utf-8"))
        from .models import LabOrder

        self.assertEqual(LabOrder.objects.get(pk=order["id"]).status, LabOrder.Status.ORDERED)


class VisitBranchChangeTests(MedicalBase):
    def test_changing_the_branch_of_an_invoiced_visit_is_refused(self):
        from django.utils import timezone

        from core.models import Branch
        from hr.models import Employee

        other = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        # طبيب في الفرع الآخر حتى لا يسقط الطلب على حارس «طبيب من فرع آخر»،
        # فيبقى الفحص على وجود الفاتورة وحده.
        other_doctor = Employee.objects.create(
            company=self.company,
            code="DOC-9",
            full_name_ar="د. فرع ثانٍ",
            branch=other,
            hire_date=timezone.localdate(),
        )
        visit = self._make_visit()
        self._make_invoice(visit["id"])
        resp = self.client.patch(
            f"/api/medical/visits/{visit['id']}/", {"branch": other.pk, "doctor": other_doctor.pk}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("فرع", str(resp.content, "utf-8"))
        from .models import Visit

        self.assertEqual(Visit.objects.get(pk=visit["id"]).branch_id, self.branch.pk)
