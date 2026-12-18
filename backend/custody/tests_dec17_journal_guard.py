"""عكس قيد مصروفات تسوية عهدة من اليومية (بند ٢/٤ — تقرير ١٧ ديسمبر).

عكس قيد المصروفات من دفتر اليومية كان يلغي المصروف من الدفتر ويترك التسوية
قائمة «مرحّلة» بمصروفاتها، فينفصل المستند عن الأستاذ بلا مسار إصلاح.
القاعدة: قيد المستند يُعكس بعكس المستند من شاشته.
"""

from decimal import Decimal

from accounting.services import reverse_journal
from custody.models import Custody, CustodySettlement
from custody.tests import CustodyTestBase, gl_balance


class CustodySettlementJournalGuardTests(CustodyTestBase):
    def _settled(self):
        data = self._issue()
        resp = self._settle(data["id"], [self._line("6000", "2000")])
        self.assertEqual(resp.status_code, 201, resp.content)
        return CustodySettlement.objects.get(pk=resp.data["id"])

    def test_expense_journal_cannot_be_reversed_from_the_ledger(self):
        settlement = self._settled()
        before = settlement.expense_journal.status
        with self.assertRaisesMessage(ValueError, "شاشة العهد"):
            reverse_journal(settlement.expense_journal, created_by=self.user)
        settlement.refresh_from_db()
        self.assertEqual(settlement.expense_journal.status, before)
        self.assertEqual(settlement.status, CustodySettlement.Status.POSTED)
        self.assertEqual(Custody.objects.get(pk=settlement.custody_id).status, Custody.Status.PARTIALLY_SETTLED)

    def test_document_reversal_still_works(self):
        settlement = self._settled()
        resp = self.client.post(f"/api/custody/settlements/{settlement.pk}/reverse/", {}, format="json")
        self.assertIn(resp.status_code, (200, 201), resp.content)
        settlement.refresh_from_db()
        self.assertEqual(settlement.status, CustodySettlement.Status.REVERSED)
        self.assertEqual(settlement.expense_journal.status, "REVERSED")
        # عكس التسوية يردّ المصروفات كاملة على العهدة: 1160 رجع 5,000.
        self.assertEqual(gl_balance(self.company, "1160"), Decimal("5000"))
