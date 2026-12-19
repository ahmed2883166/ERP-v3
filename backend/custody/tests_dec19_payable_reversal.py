"""M-041 + M-042: مستحق الموظف مربوط بسداد وكشف، وتاريخ العكس لا يسبق المستند.

- M-041: المستحق للموظف من زيادة مصروفات العهدة كان يُقيَّد على 2200
  المجمّع بلا ربط سداد ولا كشف بالموظف — لا يُعرف كم دُفع ولمن.
  الآن: سداد مربوط بالتسوية (مصدر القيد = رقم التسوية) وكشف عهدة بالموظف.
- M-042: تاريخ عكس التسوية/الصرف كان يُقبل قبل تاريخ المستند الأصلي.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError

from custody.models import Custody, CustodySettlement
from custody.services import reverse_issue, reverse_settlement
from custody.tests import CustodyTestBase, gl_balance


class CustodyPayableTests(CustodyTestBase):
    def _custody_with_overage(self):
        data = self._issue(amount="10000", date="2027-01-05")
        resp = self._settle(data["id"], [self._line("6100", "12000", "إيصال ١")], date="2027-01-20")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["payable_amount"]), Decimal("2000"))
        self.assertEqual(Decimal(resp.data["payable_outstanding"]), Decimal("2000"))
        return Custody.objects.get(pk=data["id"]), resp.data["id"]

    def test_payable_payment_partial_then_full(self):
        _custody, settlement_id = self._custody_with_overage()
        first = self.client.post(
            f"/api/custody/settlements/{settlement_id}/pay-payable/",
            {"treasury_account": self.cash.pk, "amount": "1500", "payment_date": "2027-01-25"},
            format="json",
        )
        self.assertEqual(first.status_code, 200, first.content)
        self.assertEqual(Decimal(first.data["payable_paid"]), Decimal("1500"))
        self.assertEqual(Decimal(first.data["payable_outstanding"]), Decimal("500"))
        # 2200 دائن 2000 ثم مدين 1500 = 500 متبقٍّ للموظف.
        self.assertEqual(gl_balance(self.company, "2200"), Decimal("-500"))

        over = self.client.post(
            f"/api/custody/settlements/{settlement_id}/pay-payable/",
            {"treasury_account": self.cash.pk, "amount": "800"},
            format="json",
        )
        self.assertEqual(over.status_code, 400, over.content)

        rest = self.client.post(
            f"/api/custody/settlements/{settlement_id}/pay-payable/",
            {"treasury_account": self.cash.pk},
            format="json",
        )
        self.assertEqual(rest.status_code, 200, rest.content)
        self.assertEqual(Decimal(rest.data["payable_outstanding"]), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "2200"), Decimal("0"))

    def test_payment_without_payable_refused(self):
        data = self._issue(amount="5000", date="2027-01-05")
        resp = self._settle(data["id"], [self._line("6100", "1000")], date="2027-01-20")
        self.assertEqual(resp.status_code, 201, resp.content)
        none_due = self.client.post(
            f"/api/custody/settlements/{resp.data['id']}/pay-payable/",
            {"treasury_account": self.cash.pk},
            format="json",
        )
        self.assertEqual(none_due.status_code, 400, none_due.content)

    def test_ledger_shows_payable_per_employee(self):
        _custody, settlement_id = self._custody_with_overage()
        self.client.post(
            f"/api/custody/settlements/{settlement_id}/pay-payable/",
            {"treasury_account": self.cash.pk, "amount": "500"},
            format="json",
        )
        resp = self.client.get(f"/api/custody/custodies/ledger/?employee={self.emp.pk}")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(len(resp.data["custodies"]), 1)
        row = resp.data["custodies"][0]
        self.assertEqual(Decimal(str(row["payable_accrued"])), Decimal("2000"))
        self.assertEqual(Decimal(str(row["payable_paid"])), Decimal("500"))
        self.assertEqual(Decimal(str(row["payable_outstanding"])), Decimal("1500"))
        self.assertEqual(Decimal(str(resp.data["totals"]["payable_outstanding"])), Decimal("1500"))

    def test_ledger_shows_shortage_row(self):
        # العجز (من الفرع المدموج) يظهر في الكشف بندًا مستقلًا.
        data = self._issue(amount="10000", date="2027-01-05")
        resp = self._settle(
            data["id"],
            [self._line("6100", "7000", "إيصال ١")],
            returned="2500",
            date="2027-01-20",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        short = self.client.post(
            f"/api/custody/custodies/{data['id']}/settle/",
            {"shortage_amount": "500", "shortage_reason": "عجز غير موثق", "settlement_date": "2027-01-25"},
            format="json",
        )
        # العهدة مسددة جزئيًا: التسوية الثانية تحمل العجز وتقفلها.
        self.assertEqual(short.status_code, 201, short.content)
        ledger = self.client.get(f"/api/custody/custodies/ledger/?employee={self.emp.pk}")
        self.assertEqual(ledger.status_code, 200, ledger.content)
        row = ledger.data["custodies"][0]
        self.assertEqual(Decimal(str(row["shortage"])), Decimal("500"))
        self.assertEqual(Decimal(str(row["remaining"])), Decimal("0"))


class CustodyReversalDateTests(CustodyTestBase):
    def test_settlement_reversal_before_document_date_refused(self):
        data = self._issue(amount="5000", date="2027-01-05")
        resp = self._settle(data["id"], [self._line("6100", "1000")], date="2027-01-20")
        self.assertEqual(resp.status_code, 201, resp.content)
        settlement = CustodySettlement.objects.get(pk=resp.data["id"])
        with self.assertRaises(ValidationError):
            reverse_settlement(settlement.pk, actor=self.user, reversal_date="2027-01-10")
        settlement.refresh_from_db()
        self.assertEqual(settlement.status, CustodySettlement.Status.POSTED)

    def test_issue_reversal_before_document_date_refused(self):
        data = self._issue(amount="5000", date="2027-01-05")
        with self.assertRaises(ValidationError):
            reverse_issue(data["id"], actor=self.user, reversal_date="2027-01-01")
        custody = Custody.objects.get(pk=data["id"])
        self.assertEqual(custody.status, Custody.Status.OPEN)

    def test_reversal_without_date_still_works(self):
        # الافتراضي اليوم، ولا يسبق المستند إن كان مؤرخًا في المستقبل.
        data = self._issue(amount="5000", date="2027-01-05")
        resp = self._settle(data["id"], [self._line("6100", "1000")], date="2027-01-20")
        reversed_settlement = reverse_settlement(resp.data["id"], actor=self.user)
        self.assertEqual(reversed_settlement.status, CustodySettlement.Status.REVERSED)
