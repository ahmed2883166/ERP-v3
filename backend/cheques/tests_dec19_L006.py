"""L-006 — الشيك المودع في البنك لا يُلغى بلا خطوة استرجاع.

الإيداع في البنك خطوة حقيقية: الورقة خرجت من درج المحاسب. كان
`cancel_cheque` يقبل UNDER_COLLECTION فيحوّلها إلى CANCELLED مباشرةً،
فيبقى الشيك عند البنك والدفاتر تقول ملغى، وتاريخ الإيداع يبقى على الشيك.

الصواب: يُرجع الإيداع أولًا (`revert_cheque_action` يرجعه PENDING ويمسح
تاريخ الإيداع) ثم يُلغى. الإلغاء نفسه لا يرحّل قيدًا في الحالتين.

الاختبار الأول يفشل على الكود القديم: الإلغاء يمرّ بلا استرجاع.
"""

from accounting.models import JournalEntry

from .models import Cheque
from .services import cancel_cheque, deposit_cheque, revert_cheque_action
from .tests import ChequeTests


class CancelDepositedChequeTests(ChequeTests):
    def test_cancel_deposited_cheque_is_refused_until_deposit_withdrawn(self):
        cheque = self._received("1000", due_in_days=0, number="L6-A")
        deposit_cheque(cheque, user=self.user, deposit_date=self.today)
        entries_before = JournalEntry.objects.filter(company=self.company).count()

        with self.assertRaisesMessage(ValueError, "ارجع الإيداع"):
            cancel_cheque(cheque, user=self.user, reason="إلغاء")

        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.UNDER_COLLECTION)
        self.assertEqual(cheque.deposit_date, self.today)
        # الإلغاء مرفوض قبل سحب الإيداع: لا قيد جديد.
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), entries_before)

    def test_cancel_after_withdrawing_deposit_works_and_posts_nothing(self):
        cheque = self._received("1000", due_in_days=0, number="L6-B")
        deposit_cheque(cheque, user=self.user, deposit_date=self.today)
        revert_cheque_action(cheque, user=self.user, reason="سحب من البنك", active_branch=self.branch)
        entries_before = JournalEntry.objects.filter(company=self.company).count()

        cancel_cheque(cheque, user=self.user, reason="أُلغي بعد السحب")

        cheque.refresh_from_db()
        self.assertEqual(cheque.status, Cheque.Status.CANCELLED)
        self.assertIsNone(cheque.deposit_date)
        self.assertIsNone(cheque.journal_entry)
        # fix3-5: الشيك الوارد المستحق اليوم له قيد استلام (مدين أوراق قبض /
        # دائن العميل)، فإلغاؤه يعكس ذلك القيد — قيد عكس واحد إضافي — بدل أن
        # يبقى 1120 معلّقًا بلا مستند.
        self.assertEqual(JournalEntry.objects.filter(company=self.company).count(), entries_before + 1)
