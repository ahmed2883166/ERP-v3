"""فاتورة مطالبة التأمين ثابتة بعد الإنشاء.

سيناريو المراجعة: مطالبة على فاتورة المريض «أ» قُدّمت واعتُمدت جزئيًا
(قيد إعادة تصنيف للجزء المرفوض) وحُصِّل المعتمَد، ثم محاولة نقلها
لفاتورة المريض «ب» — يجب أن تُرفض بكل الطرق وتبقى المطالبة وقيودها
وتحصيلاتها على «أ».
"""

from decimal import Decimal

from django.core.exceptions import ValidationError

from .models import InsuranceClaim, VisitInvoice, VisitPayment
from .serializers import InsuranceClaimSerializer
from .tests import MedicalBase


class ClaimInvoiceImmutableTests(MedicalBase):
    def _second_patient_invoice(self):
        patient_b = self._make_patient()
        visit_b = self._make_visit(patient_id=patient_b["id"])
        invoice_b = self._make_invoice(visit_b["id"], fee="300")
        return self._post_invoice(invoice_b["id"])

    def test_claim_invoice_cannot_move_to_other_patient_invoice(self):
        _, posted_a, _ = self._full_visit()
        posted_b = self._second_patient_invoice()

        resp = self.client.post(f"/api/medical/visit-invoices/{posted_a['id']}/submit_claim/", {}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        claim_id = resp.data["id"]
        # اعتماد جزئي: قيد إعادة تصنيف الجزء المرفوض (185) على «أ».
        resp = self.client.post(
            f"/api/medical/insurance-claims/{claim_id}/decide/",
            {"decision": "PARTIALLY_APPROVED", "approved_amount": "200"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        # تحصيل المعتمَد من التأمين على «أ».
        resp = self.client.post(
            f"/api/medical/visit-invoices/{posted_a['id']}/collect/",
            {
                "branch": self.branch.pk,
                "treasury_account": self.cash.pk,
                "kind": "INSURANCE",
                "payment_date": self.today,
                "amount": "200",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)

        claim = InsuranceClaim.objects.get(pk=claim_id)
        self.assertEqual(claim.invoice_id, posted_a["id"])
        self.assertIsNotNone(claim.journal_entry_id)
        journal_id = claim.journal_entry_id

        # 1) حفظ النموذج مباشرة.
        claim.invoice_id = posted_b["id"]
        with self.assertRaises(ValidationError):
            claim.save()
        # 2) تحديث جماعي عبر QuerySet.
        with self.assertRaises(ValidationError):
            InsuranceClaim.objects.filter(pk=claim_id).update(invoice_id=posted_b["id"])
        # 3) عبر الـserializer.
        claim.refresh_from_db()
        serializer = InsuranceClaimSerializer(claim, data={"invoice": posted_b["id"]}, partial=True)
        self.assertFalse(serializer.is_valid())
        self.assertIn("invoice", serializer.errors)
        # 4) عبر API (لا PUT/PATCH أصلًا على المطالبات).
        resp = self.client.patch(
            f"/api/medical/insurance-claims/{claim_id}/", {"invoice": posted_b["id"]}, format="json"
        )
        self.assertEqual(resp.status_code, 405, resp.content)

        # المطالبة وقيدها وتحصيلها ما زالوا على فاتورة «أ».
        claim.refresh_from_db()
        self.assertEqual(claim.invoice_id, posted_a["id"])
        self.assertEqual(claim.journal_entry_id, journal_id)
        self.assertEqual(claim.status, InsuranceClaim.Status.PARTIALLY_APPROVED)
        payments = VisitPayment.objects.filter(invoice_id=posted_a["id"], kind=VisitPayment.Kind.INSURANCE)
        self.assertEqual(payments.count(), 1)
        self.assertEqual(payments.first().amount, Decimal("200"))
        self.assertFalse(VisitPayment.objects.filter(invoice_id=posted_b["id"]).exists())
        self.assertFalse(InsuranceClaim.objects.filter(invoice_id=posted_b["id"]).exists())
        # حصص «أ» كما بعد الاعتماد الجزئي، و«ب» لم تُمس.
        invoice_a = VisitInvoice.objects.get(pk=posted_a["id"])
        self.assertEqual(invoice_a.insurance_share, Decimal("200"))
        self.assertEqual(invoice_a.patient_share, Decimal("350"))

    def test_draft_claim_invoice_also_immutable(self):
        _, posted_a, _ = self._full_visit()
        posted_b = self._second_patient_invoice()
        claim = InsuranceClaim.objects.create(
            company=self.company, invoice_id=posted_a["id"], claimed_amount=Decimal("385")
        )
        claim.invoice_id = posted_b["id"]
        with self.assertRaises(ValidationError):
            claim.save()
        claim.refresh_from_db()
        self.assertEqual(claim.invoice_id, posted_a["id"])
        # تعديل حقول أخرى على نفس الفاتورة مسموح.
        claim.policy_number = "POL-9"
        claim.save(update_fields=["policy_number"])
        claim.refresh_from_db()
        self.assertEqual(claim.policy_number, "POL-9")
