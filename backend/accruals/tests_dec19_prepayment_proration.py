"""تناسب الشهر الأول بالأيام (M-006).

المقدم يبدأ في نص الشهر: بدل ما يتحمّل شهرًا كاملًا مصروفًا، أول شهر يتحمّل
بأيام البداية الفعلية، والباقي يوزَّع على الشهور التالية، ومجموع الأقساط
يبقى مساويًا للإجمالي بالقرش. بلا تاريخ تناسب = السلوك القديم (شهر كامل).
"""

from decimal import Decimal

from .models import Prepayment
from .tests import AccrualsTestBase


class PrepaymentProrationTests(AccrualsTestBase):
    def _record(self, **extra):
        payload = {
            "expense_account": self.exp6000.pk,
            "total_amount": "12000",
            "months": 12,
            "start_month": "2025-01-01",
            "description": "إيجار يبدأ في نص الشهر",
            "treasury_account": self.cash.pk,
            "record_date": "2025-01-16",
        }
        payload.update(extra)
        return self.client.post("/api/accruals/prepayments/", payload, format="json")

    def test_without_proration_first_month_is_full(self):
        resp = self._record()
        self.assertEqual(resp.status_code, 201, resp.content)
        prep = Prepayment.objects.get(pk=resp.data["id"])
        self.assertIsNone(prep.proration_start_date)
        self.assertEqual(prep.amount_for_index(0), Decimal("1000.00"))
        self.assertEqual(sum(prep.amount_for_index(i) for i in range(prep.months)), Decimal("12000.00"))

    def test_prorated_first_month_by_days(self):
        # يناير 31 يومًا، البداية 16 يناير ⇒ 16 يومًا مستخدمة.
        resp = self._record(proration_start_date="2025-01-16")
        self.assertEqual(resp.status_code, 201, resp.content)
        prep = Prepayment.objects.get(pk=resp.data["id"])
        first = prep.amount_for_index(0)
        self.assertEqual(first, Decimal("516.13"))  # 1000 × 16/31
        # الباقي موزَّع على 11 شهرًا، والمجموع = الإجمالي بالقرش.
        total = sum(prep.amount_for_index(i) for i in range(prep.months))
        self.assertEqual(total, Decimal("12000.00"))
        # تقريب لأسفل لكل شهر (1,043.98 × 10) والباقي كله للشهر الأخير.
        self.assertEqual(prep.amount_for_index(1), Decimal("1043.98"))
        self.assertEqual(prep.amount_for_index(prep.months - 1), Decimal("1044.07"))
        # الجدول يعرض نفس الأرقام.
        schedule = {(row["year"], row["month"]): row for row in prep.schedule()}
        self.assertEqual(Decimal(schedule[(2025, 1)]["amount"]), first)

    def test_amortize_first_month_posts_prorated_amount(self):
        resp = self._record(proration_start_date="2025-01-16")
        prep = Prepayment.objects.get(pk=resp.data["id"])
        amortized = self._amortize(prep.pk, 2025, 1)
        self.assertEqual(amortized.status_code, 201, amortized.content)
        self.assertEqual(Decimal(amortized.data["amount"]), Decimal("516.13"))
        prep.refresh_from_db()
        self.assertEqual(prep.remaining_balance, Decimal("11483.87"))

    def test_single_month_with_proration_takes_the_whole_total(self):
        """شهر واحد + تناسب: الإجمالي كله في شهره، ولا يبقى شيء على 1300."""
        resp = self._record(total_amount="12000", months=1, proration_start_date="2025-01-16")
        self.assertEqual(resp.status_code, 201, resp.content)
        prep = Prepayment.objects.get(pk=resp.data["id"])
        self.assertEqual(prep.amount_for_index(0), Decimal("12000.00"))
        self.assertEqual(sum(prep.amount_for_index(i) for i in range(prep.months)), Decimal("12000.00"))
        self.assertEqual(self._amortize(prep.pk, 2025, 1).status_code, 201)
        prep.refresh_from_db()
        self.assertEqual(prep.remaining_balance, Decimal("0.00"))

    def test_small_total_rounding_does_not_overshoot(self):
        """0.12 على 8 شهور: المجموع 0.12 بالظبط (تقريب لأسفل + الباقي للأخير)."""
        resp = self._record(total_amount="0.12", months=8, proration_start_date="2025-01-16")
        self.assertEqual(resp.status_code, 201, resp.content)
        prep = Prepayment.objects.get(pk=resp.data["id"])
        amounts = [prep.amount_for_index(i) for i in range(prep.months)]
        self.assertEqual(sum(amounts), Decimal("0.12"))
        self.assertTrue(all(a >= 0 for a in amounts))

    def test_first_amount_is_prorated_while_monthly_stays_flat(self):
        """`monthly_amount` تبقى القسط المستوي (حساب)، و`first_amount` للعرض."""
        resp = self._record(proration_start_date="2025-01-16")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["first_amount"]), Decimal("516.13"))
        self.assertEqual(Decimal(resp.data["monthly_amount"]), Decimal("1000.00"))

    def test_proration_date_outside_start_month_is_rejected(self):
        bad = self._record(proration_start_date="2025-03-05")
        self.assertEqual(bad.status_code, 400, bad.content)
        self.assertFalse(Prepayment.objects.filter(description="إيجار يبدأ في نص الشهر").exists())

    def test_proration_date_first_of_month_equals_full_month(self):
        resp = self._record(proration_start_date="2025-01-01")
        prep = Prepayment.objects.get(pk=resp.data["id"])
        self.assertEqual(prep.amount_for_index(0), Decimal("1000.00"))
        self.assertEqual(sum(prep.amount_for_index(i) for i in range(prep.months)), Decimal("12000.00"))
