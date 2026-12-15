"""دفعة 14 ديسمبر — 7 (طبي): فرع قيد التحصيل مع خزينة عامة، وتاريخ التحصيل.

العيبان:
  37. التحصيل من خزينة عامة (بلا فرع) كان يُرحّل قيد الخزينة بلا فرع —
      فيغيب التحصيل عن ميزان فرع الفاتورة ويظهر في الشركة وحدها.
  39. تاريخ تحصيل مستقبلي أو قبل تاريخ الفاتورة كان مقبولًا: قبض لم يحدث
      بعد يُسجَّل في الخزينة والدفتر، أو قبض يسبق استحقاقه.
"""

import datetime
from decimal import Decimal

from django.utils import timezone


from .models import VisitPayment
from .tests import MedicalBase


class CollectJournalBranchTests(MedicalBase):
    """37: خزينة عامة بلا فرع لا تُسقط فرع قيد التحصيل."""

    def test_collect_with_general_treasury_keeps_invoice_branch(self):
        # self.cash في MedicalBase خزينة عامة بلا فرع.
        self.assertIsNone(self.cash.branch_id)
        _, posted, _ = self._full_visit()
        resp = self.client.post(
            f"/api/medical/visit-invoices/{posted['id']}/collect/",
            {
                "branch": self.branch.pk,
                "treasury_account": self.cash.pk,
                "kind": "PATIENT",
                "payment_date": self.today,
                "amount": "100",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        payment = VisitPayment.objects.get(pk=resp.data["id"])
        entry = payment.treasury_transaction.journal_entry
        self.assertEqual(entry.branch_id, self.branch.pk)

    def test_reversal_with_general_treasury_keeps_branch(self):
        _, posted, _ = self._full_visit()
        collected = self.client.post(
            f"/api/medical/visit-invoices/{posted['id']}/collect/",
            {
                "branch": self.branch.pk,
                "treasury_account": self.cash.pk,
                "kind": "PATIENT",
                "payment_date": self.today,
                "amount": "100",
            },
            format="json",
        )
        self.assertEqual(collected.status_code, 201, collected.content)
        resp = self.client.post(f"/api/medical/visit-payments/{collected.data['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        payment = VisitPayment.objects.get(pk=collected.data["id"])
        self.assertEqual(payment.reversal_transaction.journal_entry.branch_id, self.branch.pk)


class CollectDateValidationTests(MedicalBase):
    """39: لا تحصيل بتاريخ مستقبلي ولا قبل تاريخ الفاتورة."""

    def _collect(self, payment_date):
        return self.client.post(
            f"/api/medical/visit-invoices/{self.posted['id']}/collect/",
            {
                "branch": self.branch.pk,
                "treasury_account": self.cash.pk,
                "kind": "PATIENT",
                "payment_date": payment_date,
                "amount": "100",
            },
            format="json",
        )

    def setUp(self):
        super().setUp()
        _, self.posted, _ = self._full_visit()

    def test_future_collection_date_refused(self):
        tomorrow = timezone.localdate() + datetime.timedelta(days=1)
        resp = self._collect(str(tomorrow))
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("المستقبل", resp.content.decode())
        self.assertEqual(VisitPayment.objects.count(), 0)

    def test_collection_before_invoice_date_refused(self):
        yesterday = timezone.localdate() - datetime.timedelta(days=1)
        resp = self._collect(str(yesterday))
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("قبل تاريخ الفاتورة", resp.content.decode())
        self.assertEqual(VisitPayment.objects.count(), 0)

    def test_same_day_collection_accepted(self):
        resp = self._collect(self.today)
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(VisitPayment.objects.count(), 1)
        self.assertEqual(Decimal(resp.data["amount"]), Decimal("100.00"))


class VisitDeleteWithExamResultTests(MedicalBase):
    """43: حذف زيارة فيها فحص بنتيجة مسجَّلة كان يمسح السجل الطبي ويعيد 204."""

    def test_visit_with_recorded_exam_result_cannot_be_deleted(self):
        from .models import Visit

        visit = self._make_visit()
        lab = self._make_lab(visit["id"], price="150")
        self._record_result(lab["id"], result="سكر صائم 95")
        resp = self.client.delete(f"/api/medical/visits/{visit['id']}/")
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("فحص", resp.content.decode())
        self.assertTrue(Visit.objects.filter(pk=visit["id"]).exists())
        self.assertTrue(visit["id"] and self._lab_exists(visit["id"]))

    def _lab_exists(self, visit_id):
        from .models import LabOrder

        return LabOrder.objects.filter(visit_id=visit_id, result_text="سكر صائم 95").exists()

    def test_visit_with_pending_exam_and_no_result_can_be_deleted(self):
        visit = self._make_visit()
        self._make_lab(visit["id"], price="150")
        resp = self.client.delete(f"/api/medical/visits/{visit['id']}/")
        self.assertEqual(resp.status_code, 204, resp.content)
