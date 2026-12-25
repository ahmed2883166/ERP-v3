"""بند ٦٦ (حرج/جزئي) — مقدمة بلا رد عند إغلاق عقد بمنفَّذ أقل من قيمته.

المصدر: تقرير مطابقة main 2a5c8ca5، قسم (ج) بند ٦٦:
عقد 1,000,000 ومقدمة 100,000 تُسترد ١٠٪ من كل مستخلص؛ آخر مستخلص
بمنفَّذ 800,000 يسترد 80,000، فتبقى 20,000 في 2140 للأبد: العقد يُغلق
بمنفَّذ أقل من قيمته فلا يبلغ المستخلص الختامي (الذي يسترد المتبقي كله)،
ولا مستند يرد الفرق، ولا بوابة تمنع إغلاق العقد والرصيد قائم.

الإصلاح: مستند رد/تسوية (ContractAdvanceRefund) يصفّي المتبقي نقدًا
مدين 2140 / دائن الخزينة، وبوابة على انتقال حالة العقد تمنع الإنهاء أو
الإلغاء وفي 2140 رصيد مقدمة غير مسوّى.
"""

import datetime
from decimal import Decimal as D

from django.test import TestCase, override_settings

from .models import Contract, ContractAdvance
from .serializers import ContractSerializer
from .services import (
    assert_contract_advances_settled,
    contract_advance_remaining,
    refund_contract_advance,
    reverse_contract_advance,
    reverse_contract_advance_refund,
)
from .tests_dec20_contract_advance import _Fixtures

YEAR = 2026
TODAY = datetime.date(YEAR, 12, 19)


@override_settings(TEST_TODAY=TODAY)
class ContractAdvanceRefundTests(_Fixtures, TestCase):
    """الجزء غير المسترد من المقدمة يُرد بمستند، وإغلاق العقد محكوم بالرصيد."""

    def setUp(self):
        super().setUp()
        self.contract.amount = D("1000000")
        self.contract.end_date = None
        self.contract.save(update_fields=["amount", "end_date"])

    def _advance(self, amount=D("100000"), rate=D("10.00")):
        from .services import create_contract_advance

        return create_contract_advance(
            company=self.company,
            contract=self.contract,
            treasury_account=self.cash,
            advance_date=datetime.date(YEAR, 1, 15),
            amount=D(amount),
            recovery_rate=D(rate),
            user=self.approver,
        )

    def _finalise_the_billing(self):
        """بند ٦٨: إغلاق العقد يحتاج مستخلصًا ختاميًا معتمَدًا قبل بوابة المقدمة."""
        from .models import ProgressBilling

        self.billing.kind = ProgressBilling.Kind.FINAL
        self.billing.save(update_fields=["kind"])

    def _advance_with_short_execution(self):
        """عقد 1,000,000، مقدمة 100,000، منفَّذ 800,000 ⇒ 20,000 عالقة في 2140."""
        advance = self._advance()
        self.billing = self._billing(quantity=D("800"), billing_date=datetime.date(YEAR, 6, 30))
        self.assertEqual(self.gl("2140"), D("-20000"))
        self.assertEqual(advance.remaining_amount, D("20000.00"))
        return advance

    def test_refund_clears_the_unsettled_advance_from_2140(self):
        advance = self._advance_with_short_execution()
        self.cash.refresh_from_db()
        cash_before = self.cash.current_balance

        refund = refund_contract_advance(advance.pk, company=self.company, user=self.approver)

        self.assertEqual(refund.amount, D("20000.00"))
        self.assertEqual(refund.treasury_transaction.kind, "PAYMENT")
        self.assertEqual(refund.treasury_transaction.amount, D("20000.00"))
        self.assertFalse(refund.reversed)
        # 2140 صفر: لا حصة معلقة بعد إغلاق العقد، والنقد خرج بقيمة الرد.
        self.assertEqual(self.gl("2140"), D("0"))
        self.assertEqual(contract_advance_remaining(self.contract), D("0.00"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, cash_before - D("20000"))
        self.assertEqual(advance.refunded_amount, D("20000.00"))
        self.assertEqual(advance.remaining_amount, D("0.00"))

    def test_contract_close_is_blocked_while_an_advance_is_unsettled(self):
        advance = self._advance_with_short_execution()

        for target in (Contract.Status.COMPLETED, Contract.Status.CANCELLED):
            serializer = ContractSerializer(self.contract, data={"status": target}, partial=True)
            self.assertFalse(serializer.is_valid(), f"انتقال العقد إلى {target} كان يجب أن يُرفض")
            message = str(serializer.errors["status"][0])
            self.assertIn("20000", message)
            self.assertIn("2140", message)

        with self.assertRaises(ValueError):
            assert_contract_advances_settled(self.contract)

        refund_contract_advance(advance.pk, company=self.company, user=self.approver)
        self._finalise_the_billing()

        serializer = ContractSerializer(self.contract, data={"status": Contract.Status.COMPLETED}, partial=True)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        serializer.save()
        self.contract.refresh_from_db()
        self.assertEqual(self.contract.status, Contract.Status.COMPLETED)

    def test_refund_above_the_unsettled_remainder_is_refused(self):
        advance = self._advance_with_short_execution()
        with self.assertRaises(ValueError):
            refund_contract_advance(advance.pk, company=self.company, amount=D("20000.01"), user=self.approver)
        self.assertEqual(self.gl("2140"), D("-20000"))

    def test_refund_cannot_precede_the_advance_date(self):
        advance = self._advance_with_short_execution()
        with self.assertRaises(ValueError):
            refund_contract_advance(
                advance.pk,
                company=self.company,
                refund_date=datetime.date(YEAR, 1, 1),
                user=self.approver,
            )

    def test_reversing_the_refund_restores_2140_and_the_close_gate(self):
        advance = self._advance_with_short_execution()
        refund = refund_contract_advance(advance.pk, company=self.company, user=self.approver)
        self.cash.refresh_from_db()
        cash_after_refund = self.cash.current_balance

        reverse_contract_advance_refund(refund.pk, company=self.company, actor=self.approver)

        refund.refresh_from_db()
        self.assertTrue(refund.reversed)
        self.assertEqual(self.gl("2140"), D("-20000"))
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.current_balance, cash_after_refund + D("20000"))
        self.assertEqual(contract_advance_remaining(self.contract), D("20000.00"))
        serializer = ContractSerializer(self.contract, data={"status": Contract.Status.COMPLETED}, partial=True)
        self.assertFalse(serializer.is_valid())
        with self.assertRaises(ValueError):
            reverse_contract_advance_refund(refund.pk, company=self.company, actor=self.approver)

    def test_advance_with_a_refund_cannot_be_reversed_before_the_refund(self):
        advance = self._advance_with_short_execution()
        refund_contract_advance(advance.pk, company=self.company, user=self.approver)
        with self.assertRaises(ValueError):
            reverse_contract_advance(advance.pk, company=self.company, actor=self.approver)

    def test_refund_on_a_reversed_advance_is_refused(self):
        advance = self._advance()
        reverse_contract_advance(advance.pk, company=self.company, actor=self.approver)
        advance.refresh_from_db()
        self.assertEqual(advance.status, ContractAdvance.Status.REVERSED)
        with self.assertRaises(ValueError):
            refund_contract_advance(advance.pk, company=self.company, user=self.approver)

    def test_closing_gate_passes_when_the_advance_was_fully_recovered(self):
        """المستخلص الختامي يسترد المتبقي كله — لا رد ولا بوابة."""
        self._advance()
        self.billing = self._billing(quantity=D("1000"), billing_date=datetime.date(YEAR, 9, 30))
        # المستخلص هنا هو الختامي فعلًا (يسترد المتبقي كله) — بند ٦٨ يطلب وسمه.
        self._finalise_the_billing()
        self.assertEqual(self.gl("2140"), D("0"))
        self.assertEqual(assert_contract_advances_settled(self.contract), D("0.00"))
        serializer = ContractSerializer(self.contract, data={"status": Contract.Status.COMPLETED}, partial=True)
        self.assertTrue(serializer.is_valid(), serializer.errors)
