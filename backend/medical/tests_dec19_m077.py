"""M-077: شركة التأمين في المطالبة تُلتقط وقت الفاتورة لا وقت الإرسال.

قبل الإصلاح: `submit_insurance_claim` كان يقرأ `patient.insurance_company`
لحظة التقديم، فلو تغيّر تأمين المريض بين الفاتورة والتقديم حملت المطالبة
شركة أخرى غير التي حُسبت بها حصة التأمين في الفاتورة.
"""

from decimal import Decimal

from medical.models import InsuranceClaim, VisitInvoice
from medical.tests import MedicalBase


class ClaimInsuranceSnapshotTests(MedicalBase):
    def _posted_invoice(self):
        visit = self._make_visit()
        invoice = self._make_invoice(visit["id"], fee="300")
        posted = self._post_invoice(invoice["id"])
        return visit, posted

    def test_claim_uses_insurance_company_from_invoice_time(self):
        visit, posted = self._posted_invoice()
        invoice = VisitInvoice.objects.get(pk=posted["id"])
        self.assertEqual(invoice.insurance_company, "شركة التأمين الأهلية")

        # تأمين المريض يتغيّر بعد الفاتورة وقبل تقديم المطالبة.
        patient = invoice.visit.patient
        patient.insurance_company = "شركة تأمين أخرى"
        patient.insurance_policy_number = "POL-9"
        patient.save(update_fields=("insurance_company", "insurance_policy_number"))

        resp = self.client.post(f"/api/medical/visit-invoices/{posted['id']}/submit_claim/", {}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        claim = InsuranceClaim.objects.get(pk=resp.data["id"])
        self.assertEqual(claim.insurance_company, "شركة التأمين الأهلية")
        self.assertEqual(claim.policy_number, "POL-1")

    def test_legacy_invoice_without_snapshot_falls_back_to_patient(self):
        # فاتورة سُجّلت قبل وجود اللقطة: تُستخدم بيانات المريض الحالية.
        visit, posted = self._posted_invoice()
        VisitInvoice.objects.filter(pk=posted["id"]).update(insurance_company="", insurance_policy_number="")
        resp = self.client.post(f"/api/medical/visit-invoices/{posted['id']}/submit_claim/", {}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        claim = InsuranceClaim.objects.get(pk=resp.data["id"])
        self.assertEqual(claim.insurance_company, "شركة التأمين الأهلية")

    def test_insurance_share_matches_snapshot_pct(self):
        visit, posted = self._posted_invoice()
        invoice = VisitInvoice.objects.get(pk=posted["id"])
        # كشف 300 بتغطية 70% = 210، والباقي 90 على المريض.
        self.assertEqual(invoice.insurance_coverage_pct, Decimal("70"))
        self.assertEqual(invoice.insurance_share, Decimal("210.00"))
        self.assertEqual(invoice.patient_share, Decimal("90.00"))
