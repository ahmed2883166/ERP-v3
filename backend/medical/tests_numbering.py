"""ترقيم فواتير الزيارات وقت الترحيل لا وقت الإنشاء."""

import datetime

from .tests import MedicalBase
from core.dates_ar import fmt_date_ar


class VisitInvoiceNumberingTests(MedicalBase):
    def _draft_invoice(self, on_date):
        resp = self.client.post(
            "/api/medical/visits/",
            {
                "branch": self.branch.pk,
                "patient": self.patient["id"],
                "doctor": self.doctor.pk,
                "visit_date": on_date,
                "diagnosis": "كشف عام",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        visit = resp.data
        resp = self.client.post(
            f"/api/medical/visits/{visit['id']}/create_invoice/",
            {"examination_fee": "100", "invoice_date": on_date},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return resp.data

    def _post(self, invoice_id):
        return self.client.post(f"/api/medical/visit-invoices/{invoice_id}/post/", {}, format="json")

    def test_draft_invoice_has_no_number_and_post_assigns_it(self):
        invoice = self._draft_invoice(self.today)
        self.assertEqual(invoice["number"], "")
        resp = self._post(invoice["id"])
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(resp.data["number"].startswith("MINV-"))

    def test_many_draft_invoices_coexist_without_numbers(self):
        first = self._draft_invoice(self.today)
        second = self._draft_invoice(self.today)
        self.assertEqual((first["number"], second["number"]), ("", ""))

    def test_post_backdated_before_last_posted_invoice_refused(self):
        today = datetime.date.today()
        newer = self._draft_invoice(str(today))
        self.assertEqual(self._post(newer["id"]).status_code, 200)
        older = self._draft_invoice(str(today - datetime.timedelta(days=3)))
        resp = self._post(older["id"])
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn(fmt_date_ar(today), str(resp.data))
        # تبقى مسودة بلا رقم ولم تُرحّل
        from .models import VisitInvoice

        stored = VisitInvoice.objects.get(pk=older["id"])
        self.assertEqual(stored.status, VisitInvoice.Status.DRAFT)
        self.assertEqual(stored.number, "")

    def test_visit_and_claim_keep_their_numbers(self):
        """الزيارة بلا حالة مسودة فرقمها لحظة الإنشاء، والمطالبة لحظة التقديم."""
        from .models import InsuranceClaim, Visit, VisitInvoice

        invoice = self._draft_invoice(self.today)
        self.assertEqual(self._post(invoice["id"]).status_code, 200)
        visit_id = VisitInvoice.objects.get(pk=invoice["id"]).visit_id
        self.assertTrue(Visit.objects.get(pk=visit_id).number.startswith("VST-"))
        resp = self.client.post(f"/api/medical/visit-invoices/{invoice['id']}/submit_claim/", {}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        claim = InsuranceClaim.objects.get(pk=resp.data["id"])
        self.assertTrue(claim.number.startswith("CLM-"))
        self.assertEqual(VisitInvoice.objects.get(pk=invoice["id"]).status, VisitInvoice.Status.POSTED)
