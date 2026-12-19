"""MD-01: عكس فاتورة زيارة فيها دواء مصروف — رفض، أو شطب صريح بتكلفة مسماة.

القاعدة: لا عكس صامت يُسقط الإيراد ويُبقي تكلفة الدواء داخل 5000. فإما
شطب صريح بسبب مكتوب ينقل التكلفة إلى 5700 «شطب أدوية مصروفة»، وإما
تبقى الفاتورة كما هي.
"""

from decimal import Decimal

from django.db.models import Sum
from django.utils import timezone

from accounting.models import JournalEntry, JournalLine
from audit.models import AuditLog
from medical.models import PrescriptionLine, Visit, VisitInvoice
from retail.models import Stock
from medical.tests import MedicalBase, journal_lines


class ReverseDispensedInvoiceTests(MedicalBase):
    def _dispensed_posted_visit(self, fee="200"):
        """زيارة فيها دواء مصروف (٢ × ٥٠ = ١٠٠ تكلفة) وفاتورة مرحّلة."""
        visit = self._make_visit()
        product = self._make_product()
        rx = self._make_prescription(visit["id"], product, qty="2")
        self._dispense(rx["id"])
        invoice = self._make_invoice(visit["id"], fee=fee)
        posted = self._post_invoice(invoice["id"])
        return visit, posted

    def test_reverse_without_dispensing_still_works(self):
        visit = self._make_visit()
        invoice = self._make_invoice(visit["id"], fee="200")
        posted = self._post_invoice(invoice["id"])

        resp = self.client.post(f"/api/medical/visit-invoices/{posted['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], VisitInvoice.Status.REVERSED)
        self.assertEqual(Visit.objects.get(pk=visit["id"]).status, Visit.Status.OPEN)
        self.assertTrue(JournalEntry.objects.filter(source_type="visit_invoice").exists())
        self.assertFalse(JournalEntry.objects.filter(source_type="medicine_writeoff").exists())

    def test_reverse_after_dispensing_becomes_credit_note_with_explicit_writeoff(self):
        """MD-01: العكس بعد صرف الدواء لا يُمنع — يصبح إشعار دائن، والدواء يبقى
        مصرفًا والخسارة تظهر بقيد شطب صريح على 5700 بلا طلب راية أو سبب."""
        visit, posted = self._dispensed_posted_visit()
        dispensed = list(PrescriptionLine.objects.filter(prescription__visit_id=visit["id"], dispensed=True))
        stock_before = {
            (s.branch_id, s.product_id): s.quantity
            for s in Stock.objects.filter(product_id__in=[line.product_id for line in dispensed])
        }

        resp = self.client.post(f"/api/medical/visit-invoices/{posted['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)

        invoice = VisitInvoice.objects.get(pk=posted["id"])
        self.assertEqual(invoice.status, VisitInvoice.Status.REVERSED)
        self.assertEqual(Visit.objects.get(pk=visit["id"]).status, Visit.Status.OPEN)
        # قيد عكس الفاتورة وقيد شطب صريح لتكلفة الدواء.
        self.assertTrue(JournalEntry.objects.filter(reversal_of=invoice.journal_entry).exists())
        self.assertTrue(JournalEntry.objects.filter(source_type="medicine_writeoff").exists())
        # الدواء يبقى مصرفًا: لا عودة للمخزون.
        for s in Stock.objects.filter(product_id__in=[line.product_id for line in dispensed]):
            self.assertEqual(s.quantity, stock_before[(s.branch_id, s.product_id)])

    def test_write_off_posts_cost_to_named_account_and_records_reason(self):
        _, posted = self._dispensed_posted_visit()
        reason = "المريض لم يستكمل العلاج وأُتلف الدواء"

        resp = self.client.post(
            f"/api/medical/visit-invoices/{posted['id']}/reverse/",
            {"write_off_dispensed_medicine": True, "write_off_reason": reason},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        invoice = VisitInvoice.objects.get(pk=posted["id"])
        self.assertEqual(invoice.status, VisitInvoice.Status.REVERSED)

        entry = JournalEntry.objects.get(source_type="medicine_writeoff")
        self.assertEqual(entry.entry_date, max(timezone.localdate(), invoice.journal_entry.entry_date))
        lines = journal_lines(entry)
        self.assertEqual(lines["5700"], (Decimal("100"), Decimal("0")))
        self.assertEqual(lines["5000"], (Decimal("0"), Decimal("100")))
        self.assertIn(reason, entry.description)
        totals = JournalLine.objects.filter(entry=entry).aggregate(
            debit=Sum("debit"),
            credit=Sum("credit"),
        )
        self.assertEqual(totals["debit"], totals["credit"])

        log = AuditLog.objects.get(resource_type="visit_invoice", action="medicine_writeoff")
        self.assertEqual(log.details["reason"], reason)
        self.assertEqual(log.details["amount"], "100.00")
        self.assertEqual(log.details["account"], "5700")

    def test_write_off_without_reason_refused(self):
        _, posted = self._dispensed_posted_visit()
        resp = self.client.post(
            f"/api/medical/visit-invoices/{posted['id']}/reverse/",
            {"write_off_dispensed_medicine": True},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("سببًا", str(resp.data))
        self.assertFalse(JournalEntry.objects.filter(source_type="medicine_writeoff").exists())
        self.assertEqual(VisitInvoice.objects.get(pk=posted["id"]).status, VisitInvoice.Status.POSTED)

    def test_second_reversal_of_reissued_invoice_allowed_without_second_write_off(self):
        visit, posted = self._dispensed_posted_visit()
        payload = {"write_off_dispensed_medicine": True, "write_off_reason": "إتلاف"}
        resp = self.client.post(
            f"/api/medical/visit-invoices/{posted['id']}/reverse/",
            payload,
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)

        # إعادة إصدار فاتورة على الزيارة نفسها ثم عكسها مع الشطب مرة أخرى:
        # تكلفة الدواء نفسها لا تُشطب مرتين.
        reissued = self._make_invoice(visit["id"], fee="200")
        self._post_invoice(reissued["id"])
        resp = self.client.post(
            f"/api/medical/visit-invoices/{reissued['id']}/reverse/",
            payload,
            format="json",
        )
        # العكس يمرّ بلا رفض. (M-076): إعادة الفوترة أعادت تكلفة الدواء إلى
        # 5000 بعكس قيد الشطب، فعكس الفاتورة الثانية يشطبه من جديد — والقاعدة
        # الباقية أن التكلفة نفسها لا تبقى مشطوبة مرتين في الوقت نفسه: صافي
        # الشطب القائم = تكلفة الدواء مرة واحدة.
        self.assertEqual(resp.status_code, 200, resp.content)
        writeoff_net = JournalLine.objects.filter(
            entry__company=self.company,
            entry__source_type="medicine_writeoff",
            account__code="5700",
            entry__status__in=("POSTED", "REVERSED"),
        ).aggregate(debit=Sum("debit"), credit=Sum("credit"))
        dispensed_cost = sum(
            (
                line.total_cost or Decimal("0")
                for line in PrescriptionLine.objects.filter(prescription__visit_id=visit["id"], dispensed=True)
            ),
            Decimal("0"),
        )
        self.assertEqual(
            (writeoff_net["debit"] or Decimal("0")) - (writeoff_net["credit"] or Decimal("0")),
            dispensed_cost,
        )
        self.assertEqual(VisitInvoice.objects.get(pk=reissued["id"]).status, VisitInvoice.Status.REVERSED)
        self.assertEqual(Visit.objects.get(pk=visit["id"]).status, Visit.Status.OPEN)
