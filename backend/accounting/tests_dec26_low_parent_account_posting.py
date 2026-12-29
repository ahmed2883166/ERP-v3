"""منخفض ١ (تقرير المراجعة العميقة ٢٦/١٢): الترحيل على حساب أب له أبناء.

حساب له أبناء حساب تجميع: الترحيل عليه يخلط حركة الحساب بمجموع شجرته في
الميزان والتقارير، ويترك التفصيل الذي أُنشئت الأبناء له فارغًا. المنع في
نواة الترحيل يغطي كل المصادر، والقيد القديم المرحّل لا يُمسّ (العكس
يمرّر reversal_of فيُستثنى).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import ChartOfAccount, JournalEntry
from accounting.services import get_account, post_journal
from accounting.tests import make_company


class ParentAccountPostingTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.today = datetime.date.today()
        # حساب أب له ابن: 1100 «العملاء» في الدليل الافتراضي.
        self.parent = get_account(self.company, "1100")
        self.child = ChartOfAccount.objects.create(
            company=self.company,
            code="1100-01",
            name_ar="عملاء التجزئة",
            kind=ChartOfAccount.Kind.ASSET,
            parent=self.parent,
        )
        self.cash = get_account(self.company, "1000")

    def _post(self, account, amount="100", **kwargs):
        return post_journal(
            company=self.company,
            entry_date=self.today,
            description="قيد اختبار",
            lines=[
                {"account": account, "debit": Decimal(amount), "credit": Decimal("0")},
                {"account": self.cash, "debit": Decimal("0"), "credit": Decimal(amount)},
            ],
            created_by=self.user,
            # الصندوق بلا رصيد في الشركة الجديدة؛ التأكيد مطلوب للتحصيل من 1000.
            confirm_negative_treasury=True,
            **kwargs,
        )

    def test_posting_to_a_parent_account_is_refused(self):
        with self.assertRaisesMessage(ValueError, "حساب أب له حسابات فرعية"):
            self._post(self.parent)
        self.assertFalse(JournalEntry.objects.filter(company=self.company).exists())

    def test_posting_to_the_child_account_still_works(self):
        entry = self._post(self.child)
        self.assertEqual(entry.status, JournalEntry.Status.POSTED)
        debit = sum((line.debit for line in entry.lines.all()), Decimal("0"))
        credit = sum((line.credit for line in entry.lines.all()), Decimal("0"))
        self.assertEqual(debit, credit)
