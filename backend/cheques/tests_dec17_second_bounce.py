"""بند ٢/٢ — ارتداد ثانٍ بعد عكس الارتداد (تقرير ١٧ ديسمبر).

شيك محصَّل 8,000 → ارتداد (عكس التحصيل) → عكس الارتداد (عاد الشيك محصَّلًا)
→ ارتداد ثانٍ: كان ينفجر IntegrityError على قيد تفرد «عكس واحد لكل قيد»
ويترك الشيك محصَّلًا والبنك فيه الفلوس. الإصلاح: عكس قيد سبق عكسه وأُعيد
هو عكسُ قيد الإعادة، لا إنشاء عكس ثانٍ لنفس الأصل.
"""

from decimal import Decimal

from cheques.models import Cheque
from cheques.services import bounce_cheque, clear_cheque
from cheques.tests import ChequeTests


class SecondBounceTests(ChequeTests):
    def test_second_bounce_after_undoing_the_first(self):
        cheque = self._received("5000")
        clear_cheque(cheque, user=self.user)
        cheque.refresh_from_db()
        self.bank.refresh_from_db()
        bank_after_clear = self.bank.current_balance

        bounce_cheque(cheque, user=self.user)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.BOUNCED)
        first_reversal = cheque.reversal_entry
        self.assertIsNotNone(first_reversal)

        # عكس الارتداد: الشيك يعود محصَّلًا والقيد الأصلي فعّال.
        from accounting.services import reverse_journal

        reverse_journal(first_reversal, created_by=self.user)
        cheque.refresh_from_db()
        self.bank.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        self.assertEqual(self.bank.current_balance, bank_after_clear)

        # الارتداد الثاني: لا انفجار، والشيك يرتد والبنك يخرج منه المبلغ.
        bounce_cheque(cheque, user=self.user)
        cheque.refresh_from_db()
        self.bank.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.BOUNCED)
        self.assertEqual(self.bank.current_balance, bank_after_clear - Decimal("5000"))
