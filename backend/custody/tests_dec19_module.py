"""بنود موديول العهد (١٩ ديسمبر): العجز والمستحق للموظف وتاريخ العكس.

- MH-003/MH-004: عجز العهدة كان يعلق بلا مسار إقفال — ١٠٬٠٠٠ عهدة،
  ٧٬٠٠٠ مصروف و٢٬٥٠٠ مرتجع يسيب ٥٠٠ على PARTIALLY_SETTLED للأبد ويمنع
  عهدة جديدة. الآن يُقفل بتحميله على الموظف (ذمة مدينة 1150) لا مصروفًا.
- M-041: المستحق للموظف كان يُقيَّد على 2200 المجمّع بلا ربط سداد ولا
  كشف بالموظف — الآن سداد مربوط بالتسوية وكشف عهدة بالموظف.
- M-042: تاريخ عكس التسوية/الصرف كان يُقبل قبل تاريخ المستند الأصلي.
"""

from decimal import Decimal

from custody.models import Custody, CustodySettlement
from custody.services import close_custody_shortfall, reverse_issue, reverse_settlement
from custody.tests import CustodyTestBase, gl_balance
from django.core.exceptions import ValidationError


class CustodyShortfallTests(CustodyTestBase):
    def _custody_with_deficit(self):
        data = self._issue(amount="10000", date="2027-01-05")
        resp = self._settle(
            data["id"],
            [self._line("6100", "7000", "إيصال ١")],
            returned="2500",
            date="2027-01-20",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return Custody.objects.get(pk=data["id"])

    def test_shortfall_closes_custody_and_unblocks_new_issue(self):
        custody = self._custody_with_deficit()
        self.assertEqual(custody.remaining_balance, Decimal("500"))
        self.assertEqual(custody.status, Custody.Status.PARTIALLY_SETTLED)

        resp = self.client.post(
            f"/api/custody/custodies/{custody.pk}/close-shortfall/",
            {"reason": "عجز غير موثق — يُخصم من الموظف"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        custody.refresh_from_db()
        self.assertEqual(custody.status, Custody.Status.CLOSED)
        self.assertEqual(custody.remaining_balance, Decimal("0"))

        # العهدة المفتوحة كانت تمنع صرف عهدة جديدة للموظف نفسه.
        again = self.client.post(
            "/api/custody/custodies/",
            {
                "employee": self.emp.pk,
                "amount": "1000",
                "purpose": "عهدة جديدة",
                "treasury_account": self.cash.pk,
                "issue_date": "2027-02-01",
            },
            format="json",
        )
        self.assertEqual(again.status_code, 201, again.content)

    def test_shortfall_is_employee_receivable_not_expense(self):
        custody = self._custody_with_deficit()
        expense_before = gl_balance(self.company, "6100")
        close_custody_shortfall(custody, reason="عجز غير موثق", created_by=self.user)
        # 1160 يُقفل بالكامل، والذمة المدينة على 1150 تنشأ بالمبلغ المتبقي.
        self.assertEqual(gl_balance(self.company, "1160"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "1150"), Decimal("500"))
        # لا مصروف جديد: العجز ليس مصروفًا على الشركة.
        self.assertEqual(gl_balance(self.company, "6100"), expense_before)

    def test_shortfall_requires_reason_and_cannot_exceed_remaining(self):
        custody = self._custody_with_deficit()
        no_reason = self.client.post(
            f"/api/custody/custodies/{custody.pk}/close-shortfall/", {"reason": "  "}, format="json"
        )
        self.assertEqual(no_reason.status_code, 400, no_reason.content)
        too_much = self.client.post(
            f"/api/custody/custodies/{custody.pk}/close-shortfall/",
            {"reason": "عجز", "amount": "700"},
            format="json",
        )
        self.assertEqual(too_much.status_code, 400, too_much.content)
        custody.refresh_from_db()
        self.assertEqual(custody.status, Custody.Status.PARTIALLY_SETTLED)

    def test_partial_shortfall_keeps_custody_open_for_the_rest(self):
        custody = self._custody_with_deficit()
        settlement = close_custody_shortfall(
            custody, amount="200", reason="جزء من العجز محمّل الآن", created_by=self.user
        )
        self.assertEqual(settlement.covered_expense, Decimal("200"))
        custody.refresh_from_db()
        self.assertEqual(custody.remaining_balance, Decimal("300"))
        self.assertEqual(custody.status, Custody.Status.PARTIALLY_SETTLED)


class CustodyPayableTests(CustodyTestBase):
    def _custody_with_overage(self):
        data = self._issue(amount="10000", date="2027-01-05")
        resp = self._settle(data["id"], [self._line("6100", "12000", "إيصال ١")], date="2027-01-20")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Decimal(resp.data["payable_amount"]), Decimal("2000"))
        self.assertEqual(Decimal(resp.data["payable_outstanding"]), Decimal("2000"))
        return Custody.objects.get(pk=data["id"]), resp.data["id"]

    def test_payable_payment_partial_then_full(self):
        custody, settlement_id = self._custody_with_overage()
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

    def test_ledger_shows_payable_and_shortfall_per_employee(self):
        custody, settlement_id = self._custody_with_overage()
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
