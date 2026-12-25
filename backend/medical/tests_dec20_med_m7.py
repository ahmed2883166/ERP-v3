"""MED-M7 (متوسط): تواريخ التقديم والقرار والتسوية كانت `localdate()` دائمًا.

مطالبة قديمة لا يمكن تسجيلها بتاريخها الحقيقي، وقرارها لا يُقيَّد في شهره
(قيد إعادة التصنيف بتاريخ اليوم بدل تاريخ القرار). الآن تُدخل صراحةً مع
حراسة: لا مستقبل، ولا قرار قبل التقديم، ولا تسوية قبل القرار أو قبل آخر
تحصيل تأمين.
"""

import datetime
from decimal import Decimal

from medical.models import InsuranceClaim

from .tests import MedicalBase, journal_lines


class ClaimEventDateTests(MedicalBase):
    def _posted_invoice(self, fee="1000", days_ago=0):
        """فاتورة مرحّلة بتاريخ قديم عند الحاجة — التواريخ المُدخلة تُقاس عليه."""
        invoice_date = str(datetime.date.today() - datetime.timedelta(days=days_ago))
        resp = self.client.post(
            "/api/medical/visits/",
            {
                "branch": self.branch.pk,
                "patient": self.patient["id"],
                "doctor": self.doctor.pk,
                "visit_date": invoice_date,
                "diagnosis_code": "J06.9",
                "diagnosis": "نزلة برد حادة",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        visit = resp.data
        resp = self.client.post(
            f"/api/medical/visits/{visit['id']}/create_invoice/",
            {"examination_fee": fee, "invoice_date": invoice_date},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return self._post_invoice(resp.data["id"])

    def _collect(self, invoice_id, amount):
        return self.client.post(
            f"/api/medical/visit-invoices/{invoice_id}/collect/",
            {
                "branch": self.branch.pk,
                "treasury_account": self.cash.pk,
                "kind": "INSURANCE",
                "payment_date": self.today,
                "amount": amount,
            },
            format="json",
        )

    def _submit(self, invoice_id, **extra):
        return self.client.post(f"/api/medical/visit-invoices/{invoice_id}/submit_claim/", extra, format="json")

    def _yesterday(self):
        return datetime.date.today() - datetime.timedelta(days=1)

    def test_submit_accepts_an_entered_date(self):
        posted = self._posted_invoice(days_ago=10)
        day = str(self._yesterday())
        resp = self._submit(posted["id"], submitted_date=day)
        self.assertEqual(resp.status_code, 201, resp.content)
        claim = InsuranceClaim.objects.get(pk=resp.data["id"])
        self.assertEqual(str(claim.submitted_date), day)

    def test_submit_rejects_future_date(self):
        posted = self._posted_invoice()
        future = str(datetime.date.today() + datetime.timedelta(days=3))
        resp = self._submit(posted["id"], submitted_date=future)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertFalse(InsuranceClaim.objects.filter(invoice_id=posted["id"]).exists())

    def test_submit_rejects_date_before_invoice(self):
        posted = self._posted_invoice(days_ago=2)
        before = str(datetime.date.today() - datetime.timedelta(days=5))
        resp = self._submit(posted["id"], submitted_date=before)
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_submit_rejects_bad_format(self):
        posted = self._posted_invoice()
        resp = self._submit(posted["id"], submitted_date="20/12/2026")
        self.assertEqual(resp.status_code, 400, resp.content)

    def test_decision_date_is_stored_and_used_for_the_journal(self):
        posted = self._posted_invoice(days_ago=10)
        nine_days = str(datetime.date.today() - datetime.timedelta(days=9))
        claim_id = self._submit(posted["id"], submitted_date=nine_days).data["id"]
        day = str(self._yesterday())
        resp = self.client.post(
            f"/api/medical/insurance-claims/{claim_id}/decide/",
            {"decision": "PARTIALLY_APPROVED", "approved_amount": "400", "decision_date": day},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        claim = InsuranceClaim.objects.get(pk=claim_id)
        self.assertEqual(str(claim.decision_date), day)
        # قيد إعادة التصنيف بتاريخ القرار المُدخل لا بتاريخ اليوم.
        self.assertEqual(str(claim.journal_entry.entry_date), day)
        lines = journal_lines(claim.journal_entry)
        self.assertEqual(lines["1100"], (Decimal("300.00"), Decimal("0.00")))
        self.assertEqual(lines["1120"], (Decimal("0.00"), Decimal("300.00")))

    def test_decision_before_submission_is_refused(self):
        posted = self._posted_invoice()
        claim_id = self._submit(posted["id"]).data["id"]
        earlier = str(datetime.date.today() - datetime.timedelta(days=2))
        resp = self.client.post(
            f"/api/medical/insurance-claims/{claim_id}/decide/",
            {"decision": "APPROVED", "decision_date": earlier},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        claim = InsuranceClaim.objects.get(pk=claim_id)
        self.assertEqual(claim.status, InsuranceClaim.Status.SUBMITTED)

    def test_settlement_date_is_stored(self):
        posted = self._posted_invoice(days_ago=10)
        claim_id = self._submit(posted["id"]).data["id"]
        self.client.post(
            f"/api/medical/insurance-claims/{claim_id}/decide/",
            {"decision": "APPROVED"},
            format="json",
        )
        # تحصيل كامل حصة التأمين ثم التسوية بتاريخ مُدخل.
        resp = self._collect(posted["id"], "700")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(
            f"/api/medical/insurance-claims/{claim_id}/settle/",
            {"settlement_date": self.today},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        claim = InsuranceClaim.objects.get(pk=claim_id)
        self.assertEqual(claim.status, InsuranceClaim.Status.SETTLED)
        self.assertEqual(str(claim.settlement_date), self.today)

    def test_settlement_before_decision_is_refused(self):
        posted = self._posted_invoice(days_ago=10)
        claim_id = self._submit(posted["id"]).data["id"]
        self.client.post(
            f"/api/medical/insurance-claims/{claim_id}/decide/",
            {"decision": "APPROVED", "decision_date": self.today},
            format="json",
        )
        resp = self._collect(posted["id"], "700")
        self.assertEqual(resp.status_code, 201, resp.content)
        earlier = str(datetime.date.today() - datetime.timedelta(days=1))
        resp = self.client.post(
            f"/api/medical/insurance-claims/{claim_id}/settle/",
            {"settlement_date": earlier},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(InsuranceClaim.objects.get(pk=claim_id).status, InsuranceClaim.Status.APPROVED)
