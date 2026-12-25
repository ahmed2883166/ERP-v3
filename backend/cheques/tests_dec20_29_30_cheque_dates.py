"""بند ٢٩/٣٠ — أعمار الشيكات بتاريخ التقرير، وتاريخ الارتداد يحكم قيد العكس.

بند ٢٩: `_cheque_open_at` كان يقرأ زوجًا واحدًا (قيد التحصيل الحالي + قيد
عكسه). الشيك الذي حُصّل ثم ارتد ثم أُعيد تحصيله يحمل في الملف التحصيل
الأخير وحده، فتقرير تاريخي بين التحصيل الأول والارتداد كان يظهره مفتوحًا
وهو محصَّل وقتها. الإصلاح: إعادة بناء من كل أحداث التحصيل المسجَّلة.

بند ٣٠: تاريخ الارتداد كان يُقبل مستقبلًا أو قبل إصدار الشيك، وقيد العكس
كان يُرحَّل بتاريخ اليوم لا بتاريخ الإجراء.
"""

import datetime
from decimal import Decimal

from cheques.models import Cheque
from cheques.services import bounce_cheque, cheque_aging, clear_cheque, create_cheque, deposit_cheque
from cheques.tests import ChequeTests


class AgedChequeBase(ChequeTests):
    def _aged_received(self, number, amount="4000"):
        """شيك وارد صدر قبل ٦٠ يومًا واستحق قبل ٣٠ — لاختبار تواريخ التقرير."""
        return create_cheque(
            company=self.company,
            kind=Cheque.Kind.RECEIVED,
            allocate_to_balance=True,
            cheque_number=number,
            bank_name="بنك مصر",
            amount=Decimal(amount),
            issue_date=self.today - datetime.timedelta(days=60),
            due_date=self.today - datetime.timedelta(days=30),
            customer=self.customer,
            treasury_account=self.bank,
            created_by=self.user,
        )


class ChequeOpenAtTests(AgedChequeBase):
    def test_a_cheque_recollected_after_a_bounce_reads_closed_between_them(self):
        cheque = self._aged_received("CH-29")
        first_clear = self.today - datetime.timedelta(days=30)
        bounce_day = self.today - datetime.timedelta(days=10)
        clear_cheque(cheque, user=self.user, clear_date=first_clear, confirm_early_collection=True)
        cheque.refresh_from_db()
        bounce_cheque(cheque, user=self.user, bounce_date=bounce_day, reason="رصيد غير كافٍ")
        cheque.refresh_from_db()
        # الشيك المرتد يُقدَّم من جديد قبل التحصيل الثاني.
        deposit_cheque(cheque, user=self.user)
        cheque.refresh_from_db()
        clear_cheque(cheque, user=self.user, confirm_early_collection=True)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)

        # بين التحصيل الأول والارتداد كانت الورقة مصفّاة — لا تظهر مفتوحة.
        between = first_clear + datetime.timedelta(days=5)
        aging = cheque_aging(self.company, as_of_date=between)
        self.assertEqual(aging["open_count"], 0, "محصَّل وقتها — لا يظهر مفتوحًا")

        # وقبل التحصيل الأول كانت مفتوحة فعلًا.
        before = first_clear - datetime.timedelta(days=5)
        aging_before = cheque_aging(self.company, as_of_date=before)
        self.assertEqual(aging_before["open_count"], 1)
        self.assertEqual(aging_before["grand_total"], Decimal("4000.00"))

        # وبين الارتداد والتحصيل الثاني عادت مفتوحة.
        gap = bounce_day + datetime.timedelta(days=2)
        aging_gap = cheque_aging(self.company, as_of_date=gap)
        self.assertEqual(aging_gap["open_count"], 1)


class BounceDateTests(AgedChequeBase):
    def test_a_future_bounce_date_is_refused(self):
        cheque = self._aged_received("CH-30A")
        clear_cheque(cheque, user=self.user, confirm_early_collection=True)
        cheque.refresh_from_db()
        future = self.today + datetime.timedelta(days=10)
        with self.assertRaisesMessage(ValueError, "في المستقبل"):
            bounce_cheque(cheque, user=self.user, bounce_date=future, reason="رصيد غير كافٍ")
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)

    def test_a_bounce_date_before_the_issue_date_is_refused(self):
        cheque = self._aged_received("CH-30B")
        clear_cheque(cheque, user=self.user, confirm_early_collection=True)
        cheque.refresh_from_db()
        before_issue = self.today - datetime.timedelta(days=90)
        with self.assertRaisesMessage(ValueError, "يسبق تاريخ إصدار الشيك"):
            bounce_cheque(cheque, user=self.user, bounce_date=before_issue, reason="رصيد غير كافٍ")

    def test_the_reversal_entry_carries_the_action_date(self):
        cheque = self._aged_received("CH-30C")
        cleared_on = self.today - datetime.timedelta(days=15)
        bounced_on = self.today - datetime.timedelta(days=3)
        clear_cheque(cheque, user=self.user, clear_date=cleared_on, confirm_early_collection=True)
        cheque.refresh_from_db()
        bounce_cheque(cheque, user=self.user, bounce_date=bounced_on, reason="رصيد غير كافٍ")
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.BOUNCED)
        self.assertIsNotNone(cheque.reversal_entry)
        self.assertEqual(cheque.reversal_entry.entry_date, bounced_on)
