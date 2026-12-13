"""بند 9: التزامات نقدية بلا إلغاء.

الالتزام الملغى (عقد أُلغي، توريد لم يعد قائمًا) كان يبقى «مفتوحًا» للأبد
في خطة النقد وفي المتأخرات، ولا سبيل لإخراجه. المطلوب: إلغاء صريح
بحالة مستقلة، لا يُلغي التزامًا عليه دفعات مرحّلة، ويخرج من خطة النقد.
"""

from decimal import Decimal


from cash_commitments.models import CashCommitment
from cash_commitments.services import cancel_commitment, monthly_planning
from cash_commitments.tests import CashCommitmentTestBase


class CommitmentCancelTests(CashCommitmentTestBase):
    def _open(self, **kwargs):
        data = self._create(**kwargs)
        return CashCommitment.objects.get(pk=data["id"])

    def test_cancel_open_commitment(self):
        commitment = self._open()
        resp = self.client.post(
            f"/api/cash_commitments/commitments/{commitment.pk}/cancel/",
            {"reason": "أُلغي عقد الإيجار"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        commitment.refresh_from_db()
        self.assertEqual(commitment.status, CashCommitment.Status.CANCELLED)
        # لا قيد ولا حركة نقدية من الإلغاء.
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, Decimal("100000"))

    def test_cancelled_commitment_leaves_planning(self):
        commitment = self._open(due="2025-02-15")
        before = monthly_planning(self.company, 2025)
        feb_before = next(m for m in before["months"] if m["month"] == 2)
        self.assertEqual(feb_before["due_base"], Decimal("12000.00"))
        cancel_commitment(commitment, reason="لم يعد قائمًا", user=self.user)
        after = monthly_planning(self.company, 2025)
        feb_after = next(m for m in after["months"] if m["month"] == 2)
        self.assertEqual(feb_after["due_base"], Decimal("0.00"))
        self.assertEqual(feb_after["commitments_count"], 0)

    def test_cancel_is_not_undone_by_status_refresh(self):
        commitment = self._open()
        cancel_commitment(commitment, reason="ملغي", user=self.user)
        commitment.refresh_from_db()
        commitment.refresh_status()
        self.assertEqual(commitment.status, CashCommitment.Status.CANCELLED)

    def test_cancel_with_posted_payment_is_refused(self):
        commitment = self._open()
        resp = self._pay(commitment.pk, "1000")
        self.assertEqual(resp.status_code, 201, resp.content)
        resp = self.client.post(
            f"/api/cash_commitments/commitments/{commitment.pk}/cancel/", {"reason": "x"}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.content)
        commitment.refresh_from_db()
        self.assertEqual(commitment.status, CashCommitment.Status.PARTIALLY_PAID)

    def test_cancel_twice_is_refused(self):
        commitment = self._open()
        cancel_commitment(commitment, reason="ملغي", user=self.user)
        with self.assertRaisesMessage(Exception, "ملغي بالفعل"):
            cancel_commitment(commitment, reason="ملغي", user=self.user)

    def test_cancelled_commitment_not_counted_as_overdue(self):
        commitment = self._open(due="2024-12-20")
        cancel_commitment(commitment, reason="ملغي", user=self.user)
        plan = monthly_planning(self.company, 2025)
        self.assertEqual(plan["overdue_count"], 0)
