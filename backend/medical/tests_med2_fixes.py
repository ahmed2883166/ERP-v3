"""إلغاء زيارة منفذة + تعديل روشتة متداخل + حارس الفوترة + عكس بتاريخ فعلي."""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import override_settings
from django.utils import timezone

from accounting.models import JournalEntry, JournalLine
from core.clock import today as clock_today
from core.models import Period
from core.services import create_fiscal_year

from .models import InsuranceClaim, Prescription, Visit, VisitInvoice
from .tests import MedicalBase


def gl_balance(company, code, as_of):
    row = JournalLine.objects.filter(
        entry__company=company,
        entry__status__in=[JournalEntry.Status.POSTED, JournalEntry.Status.REVERSED],
        entry__entry_date__lte=as_of,
        account__code=code,
    ).aggregate(debit=Sum("debit"), credit=Sum("credit"))
    return (row["debit"] or Decimal("0")) - (row["credit"] or Decimal("0"))


def close_period_containing(company, day):
    create_fiscal_year(company, day.year)
    Period.objects.filter(
        fiscal_year__company=company,
        start_date__lte=day,
        end_date__gte=day,
    ).update(is_closed=True)


class CancelExecutedVisitTests(MedicalBase):
    def test_cancel_blocked_by_lab_result_and_dispensed_medicine(self):
        visit = self._make_visit()
        lab = self._make_lab(visit["id"])
        self._record_result(lab["id"])
        resp = self.client.post(f"/api/medical/visits/{visit['id']}/cancel/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(Visit.objects.get(pk=visit["id"]).status, Visit.Status.OPEN)

        visit2 = self._make_visit()
        product = self._make_product()
        rx = self._make_prescription(visit2["id"], product)
        self._dispense(rx["id"])
        resp = self.client.post(f"/api/medical/visits/{visit2['id']}/cancel/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(Visit.objects.get(pk=visit2["id"]).status, Visit.Status.OPEN)

    def test_cancel_allowed_without_executed_services(self):
        visit = self._make_visit()
        self._make_lab(visit["id"])  # مطلوب فقط، لا نتيجة
        resp = self.client.post(f"/api/medical/visits/{visit['id']}/cancel/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], Visit.Status.CANCELLED)

    def test_cancelled_executed_visit_blocks_year_close(self):
        from accounting.closing import pre_close_check

        visit = self._make_visit()
        lab = self._make_lab(visit["id"], price="200")
        self._record_result(lab["id"])
        # بيانات قديمة: أُلغيت قبل منع إلغاء المنفذة.
        Visit.objects.filter(pk=visit["id"]).update(status=Visit.Status.CANCELLED)
        plain = self._make_visit()
        Visit.objects.filter(pk=plain["id"]).update(status=Visit.Status.CANCELLED)

        year = create_fiscal_year(self.company, timezone.localdate().year)
        kinds = {b["kind"]: b for b in pre_close_check(self.company, year)}
        self.assertIn("uninvoiced_visits", kinds)
        labels = [item["label"] for item in kinds["uninvoiced_visits"]["items"]]
        self.assertIn(visit["number"], labels)
        self.assertNotIn(plain["number"], labels)


class PrescriptionNestedUpdateTests(MedicalBase):
    def _rx_two_lines(self):
        visit = self._make_visit()
        product = self._make_product()
        resp = self.client.post(
            "/api/medical/prescriptions/",
            {
                "visit": visit["id"],
                "notes": "أصلية",
                "lines": [
                    {"product": product.pk, "dosage": "قرص", "quantity": "2"},
                    {"medicine_name": "خارجي", "dosage": "مرة", "quantity": "1"},
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return visit, product, resp.data

    def test_notes_only_patch_keeps_lines(self):
        _, _, rx = self._rx_two_lines()
        resp = self.client.patch(f"/api/medical/prescriptions/{rx['id']}/", {"notes": "جديدة"}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["notes"], "جديدة")
        self.assertEqual(len(resp.data["lines"]), 2)

    def test_nested_quantity_add_and_delete(self):
        visit, product, rx = self._rx_two_lines()
        first, second = rx["lines"]
        # PATCH: تعديل كمية الأول، حذف الثاني، إضافة ثالث.
        resp = self.client.patch(
            f"/api/medical/prescriptions/{rx['id']}/",
            {
                "lines": [
                    {"id": first["id"], "quantity": "5"},
                    {"medicine_name": "مضاف", "quantity": "3"},
                ]
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        lines = resp.data["lines"]
        self.assertEqual(len(lines), 2)
        kept = next(line for line in lines if line["id"] == first["id"])
        self.assertEqual(Decimal(kept["quantity"]), Decimal("5"))
        self.assertEqual(kept["product"], product.pk)
        self.assertNotIn(second["id"], [line["id"] for line in lines])
        self.assertIn("مضاف", [line["medicine_name"] for line in lines])

        # PUT كامل بسطوره.
        resp = self.client.put(
            f"/api/medical/prescriptions/{rx['id']}/",
            {
                "visit": visit["id"],
                "notes": "put",
                "lines": [{"id": first["id"], "product": product.pk, "quantity": "7", "dosage": "قرصين"}],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data["lines"]), 1)
        self.assertEqual(Decimal(resp.data["lines"][0]["quantity"]), Decimal("7"))

    def test_dispensed_prescription_update_rejected(self):
        _, _, rx = self._rx_two_lines()
        # صرف جزئي لوجود سطر خارجي؛ الحالة لم تعد مسودة.
        self._dispense(rx["id"])
        resp = self.client.patch(
            f"/api/medical/prescriptions/{rx['id']}/",
            {"lines": [{"id": rx["lines"][0]["id"], "quantity": "9"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        line = Prescription.objects.get(pk=rx["id"]).lines.order_by("id").first()
        self.assertEqual(line.quantity, Decimal("2"))


class PrescriptionInvoiceGuardTests(MedicalBase):
    def test_create_and_dispense_blocked_after_posted_invoice_allowed_after_reversal(self):
        # إنشاء روشتة لزيارة مفوترة مرحّلة بلا روشتة: مرفوض.
        visit = self._make_visit()
        invoice = self._make_invoice(visit["id"], fee="200")
        self._post_invoice(invoice["id"])
        product = self._make_product()
        resp = self.client.post(
            "/api/medical/prescriptions/",
            {"visit": visit["id"], "lines": [{"product": product.pk, "quantity": "1"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)

        # صرف روشتة مسودة بعد ترحيل فاتورة زيارتها: مرفوض، وبعد عكس
        # الفاتورة مسموح، وإعادة إصدارها تلتقط الدواء المصروف.
        visit2 = self._make_visit()
        rx = self._make_prescription(visit2["id"], product, qty="2")
        invoice2 = self._make_invoice(visit2["id"], fee="200")
        self._post_invoice(invoice2["id"])
        resp = self.client.post(f"/api/medical/prescriptions/{rx['id']}/dispense/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertEqual(Prescription.objects.get(pk=rx["id"]).status, Prescription.Status.DRAFT)

        resp = self.client.post(f"/api/medical/visit-invoices/{invoice2['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        dispensed = self._dispense(rx["id"])
        self.assertEqual(dispensed["status"], Prescription.Status.DISPENSED)
        reissued = self._make_invoice(visit2["id"], fee="200")
        medicine = [line for line in reissued["lines"] if line["kind"] == "MEDICINE"]
        self.assertEqual(len(medicine), 1)
        self.assertEqual(Decimal(medicine[0]["amount"]), Decimal("200.00"))

    def test_create_and_dispense_blocked_on_cancelled_visit(self):
        visit = self._make_visit()
        product = self._make_product()
        rx = self._make_prescription(visit["id"], product)
        resp = self.client.post(f"/api/medical/visits/{visit['id']}/cancel/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.post(f"/api/medical/prescriptions/{rx['id']}/dispense/", {}, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)

        visit2 = self._make_visit()
        self.client.post(f"/api/medical/visits/{visit2['id']}/cancel/", {}, format="json")
        resp = self.client.post(
            "/api/medical/prescriptions/",
            {"visit": visit2["id"], "lines": [{"product": product.pk, "quantity": "1"}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)


# «النهاردة» مثبتة في ٢٠٢٧-٠٣-١٥: يناير بقى ماضيًا، وتاريخ العكس يقع في
# يوم التشغيل لا في تاريخ مستقبلي يرفضه الحارس. (clock_today يحترم TEST_TODAY)
@override_settings(TEST_TODAY=datetime.date(2027, 3, 15))
class ReverseAfterPeriodCloseTests(MedicalBase):
    def test_reverse_visit_invoice_actual_date_balances(self):
        today = clock_today()
        original = datetime.date(today.year, 1, 10)
        visit = self._make_visit()
        invoice = self._make_invoice(visit["id"], fee="1000")
        self._post_invoice(invoice["id"])
        inv = VisitInvoice.objects.get(pk=invoice["id"])
        # تغطية 70%: مريض 300، تأمين 700، إيراد 1000.
        VisitInvoice.objects.filter(pk=inv.pk).update(invoice_date=original)
        JournalEntry.objects.filter(pk=inv.journal_entry_id).update(entry_date=original)
        close_period_containing(self.company, original)

        resp = self.client.post(f"/api/medical/visit-invoices/{invoice['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        reversal = JournalEntry.objects.get(reversal_of_id=inv.journal_entry_id)
        self.assertEqual(reversal.entry_date, max(today, original))

        jan31 = datetime.date(today.year, 1, 31)
        # التاريخي في يناير كما كان، والتراكمي بعد العكس صفر.
        self.assertEqual(gl_balance(self.company, "1100", jan31), Decimal("300"))
        self.assertEqual(gl_balance(self.company, "1120", jan31), Decimal("700"))
        self.assertEqual(gl_balance(self.company, "4310", jan31), Decimal("-1000"))
        for code in ("1100", "1120", "4310"):
            self.assertEqual(gl_balance(self.company, code, today), Decimal("0"), code)

    def test_partial_rejection_resubmit_actual_date_shares_and_history(self):
        today = clock_today()
        original = datetime.date(today.year, 1, 10)
        visit = self._make_visit()
        invoice = self._make_invoice(visit["id"], fee="1000")
        self._post_invoice(invoice["id"])
        resp = self.client.post(f"/api/medical/visit-invoices/{invoice['id']}/submit_claim/", {}, format="json")
        self.assertEqual(resp.status_code, 201, resp.content)
        claim_id = resp.data["id"]
        # مطالبة 700، اعتماد 400، رفض 300 على المريض.
        resp = self.client.post(
            f"/api/medical/insurance-claims/{claim_id}/decide/",
            {"decision": "PARTIALLY_APPROVED", "approved_amount": "400"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        claim = InsuranceClaim.objects.get(pk=claim_id)
        inv = VisitInvoice.objects.get(pk=invoice["id"])
        self.assertEqual((inv.patient_share, inv.insurance_share), (Decimal("600.00"), Decimal("400.00")))
        JournalEntry.objects.filter(pk=claim.journal_entry_id).update(entry_date=original)
        JournalEntry.objects.filter(pk=inv.journal_entry_id).update(entry_date=original)
        close_period_containing(self.company, original)

        self.client.post(f"/api/medical/insurance-claims/{claim_id}/dispute/", {}, format="json")
        resp = self.client.post(f"/api/medical/insurance-claims/{claim_id}/resubmit/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        reversal = JournalEntry.objects.get(reversal_of_id=claim.journal_entry_id)
        self.assertEqual(reversal.entry_date, max(today, original))

        inv.refresh_from_db()
        self.assertEqual((inv.patient_share, inv.insurance_share), (Decimal("300.00"), Decimal("700.00")))
        jan31 = datetime.date(today.year, 1, 31)
        # يناير التاريخي: مريض 600 وتأمين 400؛ والتراكمي بعد إعادة
        # التقديم: مريض 300 وتأمين 700 كما قبل القرار.
        self.assertEqual(gl_balance(self.company, "1100", jan31), Decimal("600"))
        self.assertEqual(gl_balance(self.company, "1120", jan31), Decimal("400"))
        self.assertEqual(gl_balance(self.company, "1100", today), Decimal("300"))
        self.assertEqual(gl_balance(self.company, "1120", today), Decimal("700"))
