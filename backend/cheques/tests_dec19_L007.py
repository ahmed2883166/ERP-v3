"""L-007 — إعادة تقديم الشيك الوارد المرتد تمرّ بإيداع ثانٍ.

الشيك الوارد المرتد يعود للمحاسب بورقة، وتقديمه من جديد يعني إيداعًا
جديدًا بتاريخه. كان `clear_cheque` يقبل BOUNCED مباشرةً فيُحصَّل الشيك
بلا إيداع ثانٍ، ويبقى `deposit_date` بتاريخ التقديم الأول — تقديم بلا أثر.

الصواب: BOUNCED (وارد) → إيداع ثانٍ (deposit_cheque يقبل المرتد أصلًا)
→ تحصيل. الشيك الصادر لا يُودَع في البنك أصلًا (الإيداع لشيكات العملاء
الواردة فقط)، فإعادة صرفه بعد الارتداد تبقى مفتوحة كما هي.

الاختبار الأول يفشل على الكود القديم: التحصيل المباشر يمرّ.
"""

from .models import Cheque
from .services import bounce_cheque, clear_cheque, deposit_cheque
from .tests import ChequeTests


class RepresentChequeTests(ChequeTests):
    def test_clearing_bounced_received_cheque_requires_second_deposit(self):
        cheque = self._received("1000", due_in_days=0, number="L7-A")
        clear_cheque(cheque, user=self.user, treasury_account=self.bank)
        bounce_cheque(cheque, user=self.user)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.BOUNCED)

        with self.assertRaisesMessage(ValueError, "إيداع ثانٍ"):
            clear_cheque(cheque, user=self.user, treasury_account=self.bank)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.BOUNCED)

        # المسار المشروع: إيداع ثانٍ بتاريخه ثم تحصيل.
        deposit_cheque(cheque, user=self.user, deposit_date=self.today)
        clear_cheque(cheque, user=self.user, treasury_account=self.bank)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        self.assertEqual(cheque.deposit_date, self.today)

    def test_bounced_issued_cheque_can_still_be_cleared(self):
        """الشيك الصادر لا يُودَع — إعادة صرفه بعد الارتداد تبقى مفتوحة."""
        cheque = self._issued("1000", due_in_days=0, number="L7-B")
        clear_cheque(cheque, user=self.user, treasury_account=self.bank)
        bounce_cheque(cheque, user=self.user)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.BOUNCED)

        clear_cheque(cheque, user=self.user, treasury_account=self.bank)
        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CLEARED)
        self.assertIsNotNone(cheque.journal_entry)
        self.assertEqual(cheque.journal_entry.lines.count(), 2)
