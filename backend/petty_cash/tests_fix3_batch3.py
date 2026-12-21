"""دفعة 3 (متوسطة) خ-4: تسليم نثريات رجعي بعجز يفوق الرصيد الحالي يُرفض."""

from .tests import PettyCashTestBase


class Fix3HandoverGuardTests(PettyCashTestBase):
    def test_backdated_handover_shortage_beyond_current_balance_refused(self):
        fund = self._create_fund(approved="10000", funding="10000")
        fund_id = fund["id"]
        # مصروف لاحق يخفض الرصيد الحالي إلى 2000.
        self.assertEqual(self._expense(fund_id, amount="8000", date="2026-01-20").status_code, 201)
        # تسليم مؤرخ قبل المصروف: متوقع 10000 ومعدود 2000 = عجز 8000
        # يفوق الرصيد الحالي 2000 — كان يرحّل فيصير الصندوق -6000.
        resp = self.client.post(
            f"/api/petty_cash/funds/{fund_id}/handover/",
            {"to_employee": self.emp2.pk, "counted_amount": "2000", "handover_date": "2026-01-15"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.content)
