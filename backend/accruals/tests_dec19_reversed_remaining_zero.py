"""المتبقي على سجل معكوس = صفر (M-008/أ).

قبل الإصلاح كان `remaining_balance` مشتقًا من المبلغ ناقص المدفوع/المستهلك
بلا نظر للحالة. وبما أن العكس ممنوع أصلًا إذا كان هناك أقساط/دفعات مرحّلة،
فالسجل المعكوس كان يعرض **المبلغ كاملًا متبقيًا** في الشاشة والتقرير مع أن
قيد العكس ألغاه من الدفاتر. الإصلاح: الرقم المشتق يتبع الحالة (صفر
للمعكوس)، والسجل يبقى في القوائم بتاريخه وحالته — لا حذف ولا إخفاء.
"""

from decimal import Decimal

from accounting.services import effective_journal_lines

from .models import Accrual, Prepayment
from .tests import AccrualsTestBase, gl_balance


def _rows(payload):
    return payload["results"] if isinstance(payload, dict) and "results" in payload else payload


class ReversedRemainingZeroTests(AccrualsTestBase):
    def test_reversed_accrual_reports_zero_remaining(self):
        data = self._record_accrual()
        self.assertEqual(data["remaining_balance"], "12000.00")
        resp = self.client.post(f"/api/accruals/accruals/{data['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "REVERSED")
        # الرقم المشتق صفر — والسجل باقٍ بحالته.
        self.assertEqual(resp.data["remaining_balance"], "0.00")
        self.assertEqual(Accrual.objects.get(pk=data["id"]).status, Accrual.Status.REVERSED)
        detail = self.client.get(f"/api/accruals/accruals/{data['id']}/")
        self.assertEqual(detail.data["remaining_balance"], "0.00")
        # الدفاتر كما كانت: التسجيل والعكس يلغي أحدهما الآخر.
        self.assertEqual(gl_balance(self.company, "2120"), Decimal("0"))

    def test_open_accrual_remaining_unchanged(self):
        data = self._record_accrual()
        self._pay(data["id"], "5000")
        detail = self.client.get(f"/api/accruals/accruals/{data['id']}/")
        self.assertEqual(detail.data["remaining_balance"], "7000.00")

    def test_reversed_prepayment_reports_zero_remaining(self):
        data = self._record_prepayment()
        self.assertEqual(data["remaining_balance"], "12000.00")
        resp = self.client.post(f"/api/accruals/prepayments/{data['id']}/reverse/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.data["status"], "REVERSED")
        self.assertEqual(resp.data["remaining_balance"], "0.00")
        self.assertEqual(Prepayment.objects.get(pk=data["id"]).status, Prepayment.Status.REVERSED)
        # جدول الاستهلاك يحمل نفس الرقم المشتق.
        schedule = self.client.get(f"/api/accruals/prepayments/{data['id']}/schedule/")
        self.assertEqual(schedule.data["remaining_balance"], "0.00")
        self.assertEqual(gl_balance(self.company, "1300"), Decimal("0"))

    def test_active_prepayment_remaining_tracks_amortization(self):
        data = self._record_prepayment()
        self.assertEqual(self._amortize(data["id"], 2025, 1).status_code, 201)
        detail = self.client.get(f"/api/accruals/prepayments/{data['id']}/")
        self.assertEqual(detail.data["remaining_balance"], "11000.00")

    def test_reversed_records_stay_in_the_list_with_zero_remaining(self):
        """المعكوس يبقى في القائمة (تاريخ محفوظ) ومتبقيه صفر."""
        data = self._record_prepayment()
        self.client.post(f"/api/accruals/prepayments/{data['id']}/reverse/", {}, format="json")
        listing = self.client.get("/api/accruals/prepayments/")
        self.assertEqual(listing.status_code, 200, listing.content)
        row = next((r for r in _rows(listing.data) if r["id"] == data["id"]), None)
        self.assertIsNotNone(row)
        self.assertEqual(row["status"], "REVERSED")
        self.assertEqual(row["remaining_balance"], "0.00")

    def test_reversed_accrual_with_schedule_shows_zero_remaining_per_installment(self):
        """استحقاق بجدول أقساط بلا دفعات، اتعكس ⇒ كل قسط متبقيه صفر ومفيش متأخر."""
        data = self._record_accrual()
        # جدول أقساط على 3 أقساط بلا أي دفعة.
        resp = self.client.post(
            f"/api/accruals/accruals/{data['id']}/installments/",
            {
                "installments": [
                    {"due_date": "2025-01-31", "amount": "4000.00"},
                    {"due_date": "2025-02-28", "amount": "4000.00"},
                    {"due_date": "2025-03-31", "amount": "4000.00"},
                ]
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        before = self.client.get(f"/api/accruals/accruals/{data['id']}/installments/")
        self.assertEqual([row["remaining_balance"] for row in before.data["installments"]], ["4000.00"] * 3)
        # العكس مسموح: الجدول بلا دفعات مرحّلة.
        rev = self.client.post(f"/api/accruals/accruals/{data['id']}/reverse/", {}, format="json")
        self.assertEqual(rev.status_code, 200, rev.content)
        after = self.client.get(f"/api/accruals/accruals/{data['id']}/installments/")
        rows = after.data["installments"]
        self.assertEqual(len(rows), 3)
        self.assertEqual([row["remaining_balance"] for row in rows], ["0.00"] * 3)
        self.assertFalse([row for row in rows if row["overdue"]])
        # الحالة تُقرأ من الأب: ملغى لا «مفتوح» بمتبقٍ صفر.
        self.assertEqual({row["status"] for row in rows}, {"REVERSED"})
        # وقبل العكس تفضل طبيعية.
        self.assertEqual({row["status"] for row in before.data["installments"]}, {"OPEN"})
        # الأب معكوس ومتبقيه صفر كذلك.
        self.assertEqual(after.data["remaining_balance"], "0.00")

    def test_reversal_does_not_touch_journal_lines_count(self):
        """العكس يضيف قيدًا ولا يحذف سطرًا — الإصلاح في الرقم المشتق فقط."""
        data = self._record_accrual()
        before = effective_journal_lines(self.company).count()
        self.client.post(f"/api/accruals/accruals/{data['id']}/reverse/", {}, format="json")
        after = effective_journal_lines(self.company).count()
        self.assertGreater(after, before)
