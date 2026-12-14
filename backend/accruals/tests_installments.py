"""اختبارات جدولة الاستحقاق على أقساط + تنبيهات القسط المتأخر."""

import datetime
from decimal import Decimal

from alerts.services import collect_alerts
from accruals.models import Accrual
from accruals.services import accrual_installment_rows, set_accrual_installments

from .tests import AccrualsTestBase


class AccrualInstallmentTests(AccrualsTestBase):
    def _schedule(self, accrual_id, installments):
        return self.client.post(
            f"/api/accruals/accruals/{accrual_id}/installments/",
            {"installments": installments},
            format="json",
        )

    def test_non_object_installment_is_validation_error(self):
        data = self._record_accrual(amount="12000")

        resp = self._schedule(data["id"], ["2025-01-31"])

        self.assertEqual(resp.status_code, 400, resp.content)
        # المسلسل المتداخل يرفض السطر غير الكائن برسالة حقل قبل الخدمة.
        self.assertTrue("installments" in resp.data or "كائن" in str(resp.data), resp.data)
        self.assertEqual(Accrual.objects.get(pk=data["id"]).installments.count(), 0)

    def test_installment_before_record_date_refused(self):
        data = self._record_accrual(amount="12000")

        resp = self._schedule(data["id"], [{"due_date": "2025-01-05", "amount": "12000"}])

        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("لا يمكن أن يسبق", str(resp.data))
        self.assertEqual(Accrual.objects.get(pk=data["id"]).installments.count(), 0)

    def test_schedule_sum_must_equal_total(self):
        data = self._record_accrual(amount="12000")
        resp = self._schedule(
            data["id"],
            [
                {"due_date": "2025-01-31", "amount": "5000"},
                {"due_date": "2025-02-28", "amount": "6000"},
            ],
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        resp = self._schedule(
            data["id"],
            [
                {"due_date": "2025-02-28", "amount": "7000"},
                {"due_date": "2025-01-31", "amount": "5000"},
            ],
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        rows = resp.data["installments"]
        # مرتّبة بتاريخ الاستحقاق رغم ترتيب الإدخال.
        self.assertEqual([r["due_date"] for r in rows], ["2025-01-31", "2025-02-28"])
        self.assertEqual([r["status"] for r in rows], ["OPEN", "OPEN"])

    def test_payments_allocate_oldest_first_and_reverse_reopens(self):
        data = self._record_accrual(amount="12000")
        self._schedule(
            data["id"],
            [
                {"due_date": "2025-01-31", "amount": "5000"},
                {"due_date": "2025-02-28", "amount": "7000"},
            ],
        )
        pay = self._pay(data["id"], "6000")
        self.assertEqual(pay.status_code, 201, pay.content)
        resp = self.client.get(f"/api/accruals/accruals/{data['id']}/installments/")
        rows = resp.data["installments"]
        self.assertEqual(rows[0]["paid_amount"], "5000.00")
        self.assertEqual(rows[0]["status"], "PAID")
        self.assertEqual(rows[1]["paid_amount"], "1000.00")
        self.assertEqual(rows[1]["remaining_balance"], "6000.00")
        self.assertEqual(rows[1]["status"], "PARTIALLY_PAID")
        # استبدال الجدول مع دفعات مرحّلة مرفوض.
        resp = self._schedule(data["id"], [{"due_date": "2025-03-31", "amount": "12000"}])
        self.assertEqual(resp.status_code, 400, resp.content)
        # عكس الدفعة يعيد فتح القسطين.
        resp = self.client.post(f"/api/accruals/accrual-payments/{pay.data['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        resp = self.client.get(f"/api/accruals/accruals/{data['id']}/installments/")
        self.assertEqual([r["paid_amount"] for r in resp.data["installments"]], ["0.00", "0.00"])

    def test_schedule_after_payment_backfills_oldest_first(self):
        data = self._record_accrual(amount="12000")
        self._pay(data["id"], "5000")
        resp = self._schedule(
            data["id"],
            [
                {"due_date": "2025-01-31", "amount": "5000"},
                {"due_date": "2025-02-28", "amount": "7000"},
            ],
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(resp.data["installments"][0]["status"], "PAID")
        self.assertEqual(resp.data["installments"][1]["paid_amount"], "0.00")

    def test_overdue_installment_alerts_replace_accrual_alert(self):
        data = self._record_accrual(amount="12000")
        accrual = Accrual.objects.get(pk=data["id"])
        set_accrual_installments(
            accrual,
            [
                {"due_date": datetime.date(2025, 1, 31), "amount": Decimal("5000")},
                {"due_date": datetime.date(2025, 2, 28), "amount": Decimal("7000")},
            ],
            actor=self.user,
        )
        rows = accrual_installment_rows(accrual, today=datetime.date(2025, 2, 15))
        self.assertTrue(rows[0]["overdue"])
        self.assertFalse(rows[1]["overdue"])
        result = collect_alerts(self.company, today=datetime.date(2025, 2, 15))
        kinds = [a["kind"] for a in result["alerts"]]
        self.assertIn("accrual_installment_overdue", kinds)
        self.assertNotIn("accrual_overdue", kinds)
        overdue = next(a for a in result["alerts"] if a["kind"] == "accrual_installment_overdue")
        self.assertEqual(overdue["amount"], "5000.00")
        self.assertEqual(overdue["severity"], "danger")
