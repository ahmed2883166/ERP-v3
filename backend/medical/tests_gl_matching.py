"""مطابقة الأستاذ العام مع كل أنواع الذمم الطبية (مريض + تأمين)."""

from decimal import Decimal


from accounting.services import effective_journal_lines

from .tests import MedicalBase


def gl(company, code):
    rows = effective_journal_lines(company).filter(account__code=code)
    return sum((r.debit - r.credit for r in rows), Decimal("0"))


class MedicalGlMatchingTests(MedicalBase):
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

    def test_full_cycle_matches_gl_for_patient_and_insurance(self):
        # فاتورة 550: مريض 165 + تأمين 385؛ دواء مصروف بتكلفة 100.
        _, posted, _ = self._full_visit()
        self.assertEqual(gl(self.company, "1100"), Decimal("165"))
        self.assertEqual(gl(self.company, "1120"), Decimal("385"))
        self.assertEqual(gl(self.company, "4310"), Decimal("-550"))
        self.assertEqual(gl(self.company, "1200"), Decimal("-100"))
        self.assertEqual(gl(self.company, "5000"), Decimal("100"))
        # اعتماد جزئي 200: المرفوض 185 يعود على المريض.
        claim = self.client.post(f"/api/medical/visit-invoices/{posted['id']}/submit_claim/", {}, format="json")
        self.assertEqual(claim.status_code, 201, claim.content)
        resp = self.client.post(
            f"/api/medical/insurance-claims/{claim.data['id']}/decide/",
            {"decision": "PARTIALLY_APPROVED", "approved_amount": "200"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(gl(self.company, "1100"), Decimal("350"))
        self.assertEqual(gl(self.company, "1120"), Decimal("200"))
        # تحصيل المريض 350 + التأمين 200 → الذمم صفر، والخزينة 550.
        self._collect(posted["id"], "PATIENT", "350")
        self._collect(posted["id"], "INSURANCE", "200")
        self.assertEqual(gl(self.company, "1100"), Decimal("0"))
        self.assertEqual(gl(self.company, "1120"), Decimal("0"))
        self.assertEqual(gl(self.company, "1000"), Decimal("550"))
        self.assertEqual(gl(self.company, "4310"), Decimal("-550"))

    def test_reversed_insurance_collection_restores_outstanding(self):
        # اعتماد كامل 385، تحصيله، ثم عكس التحصيل → المستحق يعود 385.
        _, posted, _ = self._full_visit()
        claim = self.client.post(f"/api/medical/visit-invoices/{posted['id']}/submit_claim/", {}, format="json")
        self.client.post(
            f"/api/medical/insurance-claims/{claim.data['id']}/decide/",
            {"decision": "APPROVED"},
            format="json",
        )
        payment = self._collect(posted["id"], "INSURANCE", "385")
        self.assertEqual(gl(self.company, "1120"), Decimal("0"))
        resp = self.client.post(f"/api/medical/visit-payments/{payment['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(gl(self.company, "1120"), Decimal("385"))
        self.assertEqual(gl(self.company, "1000"), Decimal("0"))
