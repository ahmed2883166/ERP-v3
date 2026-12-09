"""إصلاحات طبية: إعادة تقديم بعد دفع المريض، عكس تحصيل بعد التسوية،
ونتيجة فحص بلا نص/مرفق."""

from decimal import Decimal

from django.core.exceptions import ValidationError

from audit.models import AuditLog

from .models import InsuranceClaim, LabOrder, VisitInvoice
from .services import patient_outstanding
from .tests import MedicalBase


class ResubmitAfterPatientPaidTests(MedicalBase):
    def _collect(self, invoice_id, kind, amount):
        resp = self.client.post(
            f"/api/medical/visit-invoices/{invoice_id}/collect/",
            {
                "branch": self.branch.pk,
                "treasury_account": self.cash.pk,
                "kind": kind,
                "payment_date": self.today,
                "amount": amount,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def test_resubmit_blocked_until_patient_overpayment_refunded(self):
        # فاتورة 550 (مريض 165 + تأمين 385)، رفض كامل، المريض دفع 550.
        _, posted, _ = self._full_visit()
        claim = self.client.post(f"/api/medical/visit-invoices/{posted['id']}/submit_claim/", {}, format="json").data
        self.client.post(
            f"/api/medical/insurance-claims/{claim['id']}/decide/", {"decision": "REJECTED"}, format="json"
        )
        payment = self._collect(posted["id"], "PATIENT", "550")

        # إعادة التقديم مرفوضة: حصته ستعود 165 وهو دفع 550.
        resp = self.client.post(f"/api/medical/insurance-claims/{claim['id']}/resubmit/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("385", str(resp.data))
        claim_obj = InsuranceClaim.objects.get(pk=claim["id"])
        self.assertEqual(claim_obj.status, InsuranceClaim.Status.REJECTED)
        invoice = VisitInvoice.objects.get(pk=posted["id"])
        self.assertEqual(patient_outstanding(invoice), Decimal("0"))

        # ردّ الزيادة بعكس تحصيل المريض، ثم إعادة التقديم والاعتماد
        # وتحصيل التأمين والمريض — المجموع 550 لا 935.
        resp = self.client.post(f"/api/medical/visit-payments/{payment['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(f"/api/medical/insurance-claims/{claim['id']}/resubmit/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.client.post(
            f"/api/medical/insurance-claims/{claim['id']}/decide/", {"decision": "APPROVED"}, format="json"
        )
        self._collect(posted["id"], "INSURANCE", "385")
        self._collect(posted["id"], "PATIENT", "165")
        invoice.refresh_from_db()
        self.assertEqual(patient_outstanding(invoice), Decimal("0"))


class ReverseInsuranceCollectionAfterSettledTests(MedicalBase):
    def test_reverse_collection_reopens_settled_claim_with_audit(self):
        _, posted, _ = self._full_visit()
        claim = self.client.post(f"/api/medical/visit-invoices/{posted['id']}/submit_claim/", {}, format="json").data
        self.client.post(
            f"/api/medical/insurance-claims/{claim['id']}/decide/",
            {"decision": "PARTIALLY_APPROVED", "approved_amount": "200"},
            format="json",
        )
        resp = self.client.post(
            f"/api/medical/visit-invoices/{posted['id']}/collect/",
            {
                "branch": self.branch.pk,
                "treasury_account": self.cash.pk,
                "kind": "INSURANCE",
                "payment_date": self.today,
                "amount": "200",
            },
            format="json",
        )
        payment = resp.data
        resp = self.client.post(f"/api/medical/insurance-claims/{claim['id']}/settle/", {}, format="json")
        self.assertEqual(resp.data["status"], "SETTLED")

        resp = self.client.post(f"/api/medical/visit-payments/{payment['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        claim_obj = InsuranceClaim.objects.get(pk=claim["id"])
        # تعود لحالة قرارها الجزئي ويُلغى تاريخ التسوية.
        self.assertEqual(claim_obj.status, InsuranceClaim.Status.PARTIALLY_APPROVED)
        self.assertIsNone(claim_obj.settlement_date)
        audit = AuditLog.objects.filter(resource_type="insurance_claim", object_id=claim["id"]).latest("id")
        self.assertEqual(audit.details["status_from"], "SETTLED")
        self.assertEqual(audit.details["status_to"], "PARTIALLY_APPROVED")
        # إعادة التحصيل والتسوية تعملان من جديد.
        self.client.post(
            f"/api/medical/visit-invoices/{posted['id']}/collect/",
            {
                "branch": self.branch.pk,
                "treasury_account": self.cash.pk,
                "kind": "INSURANCE",
                "payment_date": self.today,
                "amount": "200",
            },
            format="json",
        )
        resp = self.client.post(f"/api/medical/insurance-claims/{claim['id']}/settle/", {}, format="json")
        self.assertEqual(resp.data["status"], "SETTLED")


class LabResultRequiredTests(MedicalBase):
    def test_empty_result_refused_attachment_accepted(self):
        visit = self._make_visit()
        lab = self._make_lab(visit["id"])
        for payload in ({}, {"result_text": "   "}, {"result_text": "", "attachment_ref": " "}):
            resp = self.client.post(f"/api/medical/lab-orders/{lab['id']}/record_result/", payload, format="json")
            self.assertEqual(resp.status_code, 400, resp.content)
        order = LabOrder.objects.get(pk=lab["id"])
        self.assertEqual(order.status, LabOrder.Status.ORDERED)
        # مرفق وحده يكفي.
        resp = self.client.post(
            f"/api/medical/lab-orders/{lab['id']}/record_result/",
            {"attachment_ref": "files/lab-1.pdf"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "RESULT_READY")

    def test_result_ready_without_result_cannot_invoice(self):
        visit = self._make_visit()
        lab = self._make_lab(visit["id"])
        # حالة قديمة/مباشرة تتجاوز الخدمة: تحديث جماعي بلا نتيجة.
        LabOrder.objects.filter(pk=lab["id"]).update(status=LabOrder.Status.RESULT_READY)
        resp = self.client.post(
            f"/api/medical/visits/{visit['id']}/create_invoice/",
            {"examination_fee": "200", "invoice_date": self.today},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(VisitInvoice.objects.filter(visit_id=visit["id"]).exists())
        # والنموذج نفسه يرفض الحفظ بهذه الحالة.
        order = LabOrder.objects.get(pk=lab["id"])
        with self.assertRaises(ValidationError):
            order.save()
