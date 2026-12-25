"""CON-1: الدفعات المقدمة على عقود المقاولات.

المصدر: تقرير مراجعة المقاولات (٥ سنوات) — بندان حرجان على main 0b691fc5:
- `late_penalty_for` يحسب الغرامة التراكمية، و`approve_billing` كان يخصمها
  كاملة في كل مستخلص بعد التسليم، ويرفض المستخلص كله إذا تجاوزت قيمته.
- لا دفعة مقدمة على عقود المقاولات ولا استرداد لها، فمقدمة العميل تبقى في
  2140 بلا مسار، وبند خصم على 2140 مرفوض.
"""

import datetime
from decimal import Decimal as D

from django.test import TestCase, override_settings

from .models import (
    BillingLine,
    ContractAdvance,
    ContractAdvanceRecovery,
    ProgressBilling,
)
from .services import (
    approve_billing,
    contract_advance_remaining,
    create_contract_advance,
    reverse_billing,
    reverse_contract_advance,
)
from .tests_con1_fixes import ContractingCon1Tests

YEAR = 2026
TODAY = datetime.date(YEAR, 12, 19)
DELIVERY = datetime.date(YEAR, 9, 29)  # ٩١ يومًا بعد ٣٠ يونيو


class _Fixtures:
    def setUp(self):
        # العقد بنسبة محجوز ٠ لأن هذه التستات لا تختبر المحجوز: المستخلص
        # هنا بنسبة ٠ (حارس بند ٦٩ يرفض نسبة أقل من نسبة العقد).
        ContractingCon1Tests.setUp(self)
        self.contract.retention_rate = D("0")
        self.contract.save(update_fields=["retention_rate"])

    def gl(self, code):
        from accounting.services import effective_journal_lines

        rows = effective_journal_lines(self.company).filter(account__code=code)
        return sum((row.debit - row.credit for row in rows), D("0"))

    def _billing(self, quantity, billing_date, tax_rate=D("0"), retention_rate=D("0")):
        billing = ProgressBilling.objects.create(
            company=self.company,
            project=self.project,
            contract=self.contract,
            billing_date=billing_date,
            retention_rate=retention_rate,
            tax_rate=tax_rate,
            created_by=self.user,
        )
        BillingLine.objects.create(
            billing=billing, boq_item=self.boq, executed_quantity=D(quantity), unit_price=D("1000")
        )
        return approve_billing(billing.pk, company=self.company, actor=self.approver)


@override_settings(TEST_TODAY=TODAY)
class ContractAdvanceTests(_Fixtures, TestCase):
    """دفعة مقدمة على العقد: تُقبض على 2140 وتُسترد من المستخلصات حتى الصفر."""

    def setUp(self):
        super().setUp()
        self.contract.amount = D("1000000")
        self.contract.end_date = None
        self.contract.save(update_fields=["amount", "end_date"])

    def _advance(self, amount=D("100000"), rate=D("10.00"), advance_date=None):
        return create_contract_advance(
            company=self.company,
            contract=self.contract,
            treasury_account=self.cash,
            advance_date=advance_date or datetime.date(YEAR, 1, 15),
            amount=D(amount),
            recovery_rate=D(rate),
            user=self.approver,
        )

    def test_receiving_the_advance_posts_to_customer_advances_and_cash(self):
        advance = self._advance()
        self.assertEqual(advance.status, ContractAdvance.Status.POSTED)
        self.assertTrue(advance.number.startswith("CADV-"))
        self.assertEqual(self.gl("2140"), D("-100000"))
        self.assertEqual(advance.treasury_transaction.kind, "RECEIPT")
        self.assertEqual(advance.treasury_transaction.amount, D("100000"))
        self.assertEqual(advance.remaining_amount, D("100000.00"))
        self.assertEqual(contract_advance_remaining(self.contract), D("100000.00"))

    def test_recovery_runs_with_each_billing_and_clears_2140_at_the_final_one(self):
        self._advance()
        first = self._billing("400", datetime.date(YEAR, 6, 15))
        # 10% من 400,000.
        self.assertEqual(first.advance_deducted, D("40000.00"))
        self.assertEqual(first.net_amount, D("360000.00"))
        self.assertEqual(self.gl("2140"), D("-60000"))
        self.assertEqual(self.gl("1100"), D("360000"))
        final = self._billing("600", datetime.date(YEAR, 7, 15))
        # المستخلص الختامي (مجموع المعتمد = قيمة العقد) يسترد المتبقي كله.
        self.assertEqual(final.advance_deducted, D("60000.00"))
        self.assertEqual(final.net_amount, D("540000.00"))
        self.assertEqual(self.gl("2140"), D("0"))
        self.assertEqual(contract_advance_remaining(self.contract), D("0.00"))

    def test_reversing_the_billing_puts_the_advance_back(self):
        self._advance()
        first = self._billing("400", datetime.date(YEAR, 6, 15))
        self.assertEqual(first.advance_recoveries.count(), 1)
        reverse_billing(first.pk, company=self.company, actor=self.approver)
        recovery = ContractAdvanceRecovery.objects.get(billing=first)
        self.assertEqual(recovery.status, ContractAdvanceRecovery.Status.REVERSED)
        self.assertEqual(contract_advance_remaining(self.contract), D("100000.00"))
        self.assertEqual(self.gl("2140"), D("-100000"))

    def test_recovery_never_exceeds_the_remaining_advance(self):
        self._advance(amount=D("5000"), rate=D("50.00"))
        billing = self._billing("400", datetime.date(YEAR, 6, 15))
        # النسبة 50% = 200,000، والسقف المتبقي 5,000.
        self.assertEqual(billing.advance_deducted, D("5000.00"))
        self.assertEqual(self.gl("2140"), D("0"))

    def test_advance_above_the_contract_value_is_refused(self):
        self.contract.amount = D("80000")
        self.contract.save(update_fields=["amount"])
        with self.assertRaisesMessage(ValueError, "يتجاوز قيمة العقد"):
            self._advance(amount=D("100000"))

    def test_advance_cannot_be_reversed_after_it_was_recovered(self):
        advance = self._advance()
        self._billing("400", datetime.date(YEAR, 6, 15))
        with self.assertRaisesMessage(ValueError, "اعكس المستخلصات أولًا"):
            reverse_contract_advance(advance.pk, company=self.company, actor=self.approver)

    def test_advance_reversal_before_any_recovery_reverses_the_cash_receipt(self):
        advance = self._advance()
        reversed_advance = reverse_contract_advance(advance.pk, company=self.company, actor=self.approver)
        self.assertEqual(reversed_advance.status, ContractAdvance.Status.REVERSED)
        self.assertEqual(self.gl("2140"), D("0"))
        self.assertEqual(self.gl("1000"), D("500000"))  # رأس مال العقد فقط، لا قبض قائم
        self.assertEqual(contract_advance_remaining(self.contract), D("0.00"))
