"""مراجعة 16/12 — القسم ١ بند ٤: إعادة تقييم الحسابات — تشغيل الشركة ثم
الفرع يرحّل الفرق مرتين.

سيناريو التقرير: قيد قبض 100$ بسعر 50 على 1010 في الفرع الرئيسي، إعادة
تقييم على مستوى الشركة بسعر 55 (+500) فصار الرصيد 5500، ثم معاينة الفرع
نفسه أظهرت القيمة الدفترية 5000 والفرق +500 من جديد وترحيلها جعل الرصيد
6000 والربح 1000.

الإصلاح: قيد إعادة التقييم على مستوى الشركة يوزّع سطوره على الفروع
(JournalLine.branch)، فمعاينة الفرع تقرأ نصيبه من ذلك القيد ولا تعيد
ترحيل الفرق. قيد قديم بلا توزيع لا يمكن نسبته لفرع، فمعاينة الفرع ترفض
بصريح بدل أن ترحّل الفرق مرتين.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import JournalEntry, JournalLine
from accounting.services import get_account, post_journal
from core.models import Branch
from core.services import get_or_create_currency
from currency.models import ExchangeRate
from currency.services import revaluation_preview, revalue_currency
from retail.tests import make_company

DAY_1 = datetime.date(2026, 5, 4)
DAY_2 = datetime.date(2026, 5, 5)
DAY_3 = datetime.date(2026, 5, 6)


def gl_balance(company, code):
    total = Decimal("0")
    for line in JournalLine.objects.filter(entry__company=company, account__code=code):
        total += line.debit - line.credit
    return total


class RevaluationScopeTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.other_branch = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self.usd = get_or_create_currency("USD")
        self.bank = get_account(self.company, "1010")
        self.revenue = get_account(self.company, "4000")
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=DAY_1, rate=Decimal("50"))
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=DAY_2, rate=Decimal("55"))

    def _fc_receipt(self, branch, fc="100", rate_day=DAY_1):
        post_journal(
            company=self.company,
            entry_date=rate_day,
            description=f"إيداع دولاري — {branch.name}",
            currency=self.usd,
            branch=branch,
            lines=[
                {"account": self.bank, "debit_fc": Decimal(fc), "credit_fc": Decimal("0")},
                {"account": self.revenue, "debit_fc": Decimal("0"), "credit_fc": Decimal(fc)},
            ],
        )

    def test_branch_preview_after_company_revaluation_is_zero(self):
        """تشغيل الشركة ثم الفرع: لا فرق متبقٍّ ولا قيد ثانٍ."""
        self._fc_receipt(self.branch)

        entry, company_preview = revalue_currency(self.company, self.usd, DAY_2, user=self.user)
        self.assertIsNotNone(entry)
        self.assertEqual(company_preview["total_difference"], "500.00")
        self.assertEqual(gl_balance(self.company, "1010"), Decimal("5500.00"))

        branch_preview = revaluation_preview(self.company, self.usd, DAY_2, branch=self.branch)
        self.assertEqual(branch_preview["total_difference"], "0.00")
        self.assertEqual(branch_preview["details"], [])

        second, preview = revalue_currency(self.company, self.usd, DAY_2, user=self.user, branch=self.branch)
        self.assertIsNone(second)
        self.assertEqual(preview["total_difference"], "0.00")
        self.assertEqual(gl_balance(self.company, "1010"), Decimal("5500.00"))
        self.assertEqual(gl_balance(self.company, "4720"), Decimal("-500.00"))

    def test_company_revaluation_distributes_lines_to_each_branch(self):
        """قيد الشركة يحمل نصيب كل فرع على سطوره، وكل معاينة فرع تصفر."""
        self._fc_receipt(self.branch)
        self._fc_receipt(self.other_branch)

        entry, company_preview = revalue_currency(self.company, self.usd, DAY_2, user=self.user)
        self.assertIsNotNone(entry)
        self.assertEqual(company_preview["total_difference"], "1000.00")
        tagged = set(JournalLine.objects.filter(entry=entry, account=self.bank).values_list("branch_id", flat=True))
        self.assertEqual(tagged, {self.branch.pk, self.other_branch.pk})

        for branch in (self.branch, self.other_branch):
            preview = revaluation_preview(self.company, self.usd, DAY_2, branch=branch)
            self.assertEqual(preview["total_difference"], "0.00", branch.name)
            posted, _ = revalue_currency(self.company, self.usd, DAY_2, user=self.user, branch=branch)
            self.assertIsNone(posted, branch.name)
        self.assertEqual(gl_balance(self.company, "1010"), Decimal("11000.00"))
        self.assertEqual(gl_balance(self.company, "4720"), Decimal("-1000.00"))

    def test_branch_revaluation_at_a_new_rate_posts_only_the_branch_share(self):
        """بعد تقييم الشركة، فرق سعر جديد يُرحَّل على الفرع بنصيبه وحده."""
        self._fc_receipt(self.branch)
        self._fc_receipt(self.other_branch)
        revalue_currency(self.company, self.usd, DAY_2, user=self.user)
        ExchangeRate.objects.create(company=self.company, currency=self.usd, rate_date=DAY_3, rate=Decimal("56"))

        preview = revaluation_preview(self.company, self.usd, DAY_3, branch=self.branch)
        self.assertEqual(preview["total_difference"], "100.00")
        entry, _ = revalue_currency(self.company, self.usd, DAY_3, user=self.user, branch=self.branch)
        self.assertIsNotNone(entry)
        self.assertEqual(entry.branch_id, self.branch.pk)
        self.assertEqual(gl_balance(self.company, "1010"), Decimal("11100.00"))

        untouched = revaluation_preview(self.company, self.usd, DAY_3, branch=self.other_branch)
        self.assertEqual(untouched["total_difference"], "100.00")

    def test_company_preview_after_branch_revaluation_leaves_no_double_count(self):
        """الترتيب المعاكس (فرع ثم شركة) لا يضاعف: الشركة ترى نصيب الفرع."""
        self._fc_receipt(self.branch)
        branch_entry, _ = revalue_currency(self.company, self.usd, DAY_2, user=self.user, branch=self.branch)
        self.assertIsNotNone(branch_entry)

        company_preview = revaluation_preview(self.company, self.usd, DAY_2)
        self.assertEqual(company_preview["total_difference"], "0.00")
        posted, _ = revalue_currency(self.company, self.usd, DAY_2, user=self.user)
        self.assertIsNone(posted)
        self.assertEqual(gl_balance(self.company, "1010"), Decimal("5500.00"))

    def test_legacy_company_entry_without_branch_split_blocks_branch_run(self):
        """قيد شركة قديم بلا توزيع على الفروع: المعاينة ترفض بصريح لا تضاعف."""
        self._fc_receipt(self.branch)
        # قيد إعادة تقييم قديم على مستوى الشركة (بلا فرع على القيد أو السطور).
        post_journal(
            company=self.company,
            entry_date=DAY_2,
            description="إعادة تقييم قديمة",
            source_type="fx_revaluation",
            source_id=f"USD:{DAY_2}",
            lines=[
                {"account": self.bank, "debit": Decimal("500"), "credit": Decimal("0")},
                {"account": get_account(self.company, "4720"), "debit": Decimal("0"), "credit": Decimal("500")},
            ],
        )
        with self.assertRaises(ValueError) as ctx:
            revaluation_preview(self.company, self.usd, DAY_2, branch=self.branch)
        self.assertIn("على مستوى الشركة", str(ctx.exception))

        with self.assertRaises(ValueError):
            revalue_currency(self.company, self.usd, DAY_2, user=self.user, branch=self.branch)
        self.assertEqual(gl_balance(self.company, "1010"), Decimal("5500.00"))

    def test_company_scope_still_sees_everything(self):
        """معاينة الشركة تشمل سطور كل الفروع وقيدها القديم بلا تكرار."""
        self._fc_receipt(self.branch)
        self._fc_receipt(self.other_branch)
        revalue_currency(self.company, self.usd, DAY_2, user=self.user)
        preview = revaluation_preview(self.company, self.usd, DAY_2)
        self.assertEqual(preview["total_difference"], "0.00")
        self.assertEqual(JournalEntry.objects.filter(source_type="fx_revaluation").count(), 1)
