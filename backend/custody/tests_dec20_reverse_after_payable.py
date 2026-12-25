"""بند ٤٤ — عكس تسوية عهدة بعد سداد مستحق الموظف.

التسوية التي زادت مصروفاتها عن العهدة تُقيّد المستحق دائنًا 2200، وسداده
حركة خزينة (مدين 2200 / دائن الخزينة). عكس التسوية كان يعكس قيد المصروفات
ومنه دائن 2200 بينما حركة السداد تبقى: 2200 يصير مدينًا 2,000 بلا مستحق،
والموظف يظهر مدينًا للشركة بمبلغ قبضه، والعهدة تعود مفتوحة بمبلغها كاملًا.
"""

from decimal import Decimal

from custody.models import Custody, CustodySettlement
from custody.tests import CustodyTestBase, gl_balance
from treasury.models import TreasuryTransaction
from treasury.services import reverse_treasury_transaction


class ReverseAfterPayablePaidTests(CustodyTestBase):
    def _settled_with_payable(self):
        data = self._issue(amount="10000", date="2027-01-05")
        resp = self._settle(data["id"], [self._line("6100", "12000", "إيصال ١")], date="2027-01-20")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["payable_amount"]), Decimal("2000"))
        return Custody.objects.get(pk=data["id"]), resp.data["id"]

    def _pay(self, settlement_id, amount="2000"):
        resp = self.client.post(
            f"/api/custody/settlements/{settlement_id}/pay-payable/",
            {"treasury_account": self.cash.pk, "amount": amount, "payment_date": "2027-01-25"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp

    def _reverse(self, settlement_id, date="2027-02-05"):
        return self.client.post(
            f"/api/custody/settlements/{settlement_id}/reverse/", {"reversal_date": date}, format="json"
        )

    def test_reversal_is_refused_while_the_payable_is_paid(self):
        custody, settlement_id = self._settled_with_payable()
        self._pay(settlement_id)
        resp = self._reverse(settlement_id)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("سُدّد من مستحق هذه التسوية", str(resp.data))
        # لا أثر: التسوية ما زالت مرحّلة، والعهدة مغلقة، و2200 مصفّى.
        self.assertEqual(CustodySettlement.objects.get(pk=settlement_id).status, CustodySettlement.Status.POSTED)
        custody.refresh_from_db()
        self.assertEqual(custody.status, Custody.Status.CLOSED)
        self.assertEqual(gl_balance(self.company, "2200"), Decimal("0"))

    def test_reversal_works_after_the_payment_is_reversed(self):
        custody, settlement_id = self._settled_with_payable()
        self._pay(settlement_id)
        payment = TreasuryTransaction.objects.get(
            company=self.company,
            journal_entry__source_type="custody_payable_payment",
            journal_entry__source_id=str(settlement_id),
        )
        reverse_treasury_transaction(payment, created_by=self.user)
        resp = self._reverse(settlement_id)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(gl_balance(self.company, "2200"), Decimal("0"))
        custody.refresh_from_db()
        self.assertEqual(custody.status, Custody.Status.OPEN)

    def test_partial_payment_also_blocks_reversal(self):
        _custody, settlement_id = self._settled_with_payable()
        self._pay(settlement_id, amount="500")
        resp = self._reverse(settlement_id)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("500", str(resp.data))
