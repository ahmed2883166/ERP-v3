"""دفعة ٢ خ-٤: تسليم رجعي بعجز يفوق الرصيد الحالي مرفوض كالجرد."""

from petty_cash.tests import PettyCashTestBase


class Fix2HandoverBackdatedTests(PettyCashTestBase):
    def test_backdated_handover_shortage_above_current_balance_is_refused(self):
        fund = self._create_fund(approved="10000", funding="10000")
        # مصروف لاحق يخفض الحالي إلى 2,000.
        resp = self._expense(fund["id"], amount="8000", date="2026-02-10")
        self.assertEqual(resp.status_code, 201, resp.content)
        other = self._employee("E099")
        # تسليم مؤرخ قبل المصروف بعدّ 2,000: عجز 8,000 على متوقع 10,000
        # كان يجعل الصندوق −6,000.
        hand = self.client.post(
            f"/api/petty_cash/funds/{fund['id']}/handover/",
            {"to_employee": other.pk, "counted_amount": "2000", "handover_date": "2026-01-15"},
            format="json",
        )
        self.assertEqual(hand.status_code, 400, hand.content)
        self.assertIn("أكبر من رصيد الصندوق الحالي", str(hand.data))
