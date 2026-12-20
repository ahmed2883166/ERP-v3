"""TRE-6 — رسوم الارتداد: شيك مرتد فقط، ورسوم واحدة لكل ارتداد.

كانت الرسوم تُقبل على الشيك الملغى (لم يُعرض على البنك أصلًا) وتُكرر على
نفس الارتداد بلا أي فحص — مصروف بنكي وهمي يتكرر في الخزينة.
"""

import datetime
from decimal import Decimal

from accounting.services import get_account
from treasury.models import TreasuryTransaction
from treasury.services import post_treasury_transaction
from cheques.models import Cheque
from cheques.services import bounce_cheque, cancel_cheque, charge_bounce_fee
from cheques.tests_dec19_bounce_replacement_and_fee import ChequeReplaceBase


class BounceFeeGuardTests(ChequeReplaceBase):
    def setUp(self):
        super().setUp()
        # رصيد افتتاحي للبنك حتى لا تُرفض الرسوم برصيد سالب.
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.bank,
            kind=TreasuryTransaction.Kind.RECEIPT,
            amount=Decimal("10000"),
            transaction_date=datetime.date.today(),
            description="تمويل البنك",
        )

    def _bounced(self, number="CH-FEE"):
        cheque = self._cheque(number=number)
        bounce_cheque(cheque, user=self.user, reason="رصيد غير كافٍ")
        cheque.refresh_from_db()
        return cheque

    def _fee(self, cheque, amount="50"):
        return charge_bounce_fee(
            cheque,
            amount=Decimal(amount),
            expense_account=get_account(self.company, "6000"),
            treasury_account=self.bank,
            user=self.user,
        )

    def test_fee_on_bounced_cheque_is_allowed(self):
        cheque = self._bounced()
        movement = self._fee(cheque)
        self.assertIsNotNone(movement.pk)

    def test_second_fee_on_same_bounce_is_refused(self):
        cheque = self._bounced("CH-FEE-2")
        self._fee(cheque)
        with self.assertRaisesMessage(ValueError, "مسجَّلة بالفعل"):
            self._fee(cheque)

    def test_fee_on_cancelled_cheque_is_refused(self):
        cheque = self._cheque(number="CH-FEE-3")
        cancel_cheque(cheque, user=self.user, reason="أُلغي قبل التسليم")
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CANCELLED)
        with self.assertRaisesMessage(ValueError, "على شيك مرتد"):
            self._fee(cheque)

    def test_second_bounce_same_day_with_confirmation_and_reason_is_allowed(self):
        # ارتداد حقيقي ثانٍ في نفس اليوم (أُعيد إيداعه وارتد): يُقبل بتأكيد
        # صريح وسبب مكتوب، ويُسجَّل بحساب المصروف نفسه.
        cheque = self._bounced("CH-FEE-4")
        first = self._fee(cheque)
        second = charge_bounce_fee(
            cheque,
            amount=Decimal("75"),
            expense_account=get_account(self.company, "6000"),
            treasury_account=self.bank,
            user=self.user,
            confirm_duplicate_bounce=True,
            duplicate_bounce_reason="أُعيد إيداعه وارتد ثانية في نفس اليوم",
        )
        self.assertNotEqual(first.pk, second.pk)
        self.assertEqual(second.amount, Decimal("75.00"))

    def test_second_bounce_same_day_without_reason_is_refused(self):
        cheque = self._bounced("CH-FEE-5")
        self._fee(cheque)
        with self.assertRaisesMessage(ValueError, "سبب تسجيل رسوم ارتداد ثانية"):
            charge_bounce_fee(
                cheque,
                amount=Decimal("75"),
                expense_account=get_account(self.company, "6000"),
                treasury_account=self.bank,
                user=self.user,
                confirm_duplicate_bounce=True,
            )

    def test_cancel_bounced_cheque_with_fee_is_refused(self):
        # الإلغاء برسوم قائمة يترك مصروفًا بلا مستند — يُعكس الرسوم أولًا.
        cheque = self._bounced("CH-FEE-6")
        self._fee(cheque)
        with self.assertRaisesMessage(ValueError, "اعكس رسوم الارتداد الأول"):
            cancel_cheque(cheque, user=self.user, reason="لن يُستخدم")
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.BOUNCED)

    def test_fee_defaults_to_bank_charges_account(self):
        # بلا حساب مصروف صريح: الرسوم تروح على 6010 «مصروفات بنكية وعمولات»،
        # لا على 6000 المصروفات العمومية.
        cheque = self._bounced("CH-FEE-7")
        movement = charge_bounce_fee(
            cheque,
            amount=Decimal("50"),
            treasury_account=self.bank,
            user=self.user,
        )
        codes = {line.account.code for line in movement.journal_entry.lines.all()}
        self.assertIn("6010", codes)
        self.assertNotIn("6000", codes)
