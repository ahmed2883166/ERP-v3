"""موازنة حساب أب: صافي الشجرة لا مجموع الحركات الموجبة (٢٠ ديسمبر ٢٠٢٦).

بند من مراجعة خارجية: `_budget_overrun_warnings` كان يستبعد الحسابات التي
صافي حركتها في القيد ≤ صفر **قبل** جمع شجرة الأب. فتسوية دائنة ٨٠ على حساب
فرعي كانت تختفي، ويُحسب ١٠٠ وحده — فيصدر تحذير تجاوز أكبر من الحقيقي.

الصواب: الحركات تُجمع بإشاراتها داخل الشجرة، والسقف يُقارن بالصافي. القيد
الذي صافيه ≤ صفر لا تحذير عليه أصلًا (شرط `delta <= 0` بعد الجمع).
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import BudgetOverrunConfirmationRequired, get_account, post_journal
from budgets.models import BudgetLine
from budgets.tests import make_company
from core.services import create_fiscal_year


class ParentBudgetNetMovementTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.fy = create_fiscal_year(self.company, 2026)
        self.parent = get_account(self.company, "6000")
        self.child_a = ChartOfAccount.objects.create(
            company=self.company,
            code="6001",
            name_ar="مصروف فرعي أ",
            kind=ChartOfAccount.Kind.EXPENSE,
            parent=self.parent,
        )
        self.child_b = ChartOfAccount.objects.create(
            company=self.company,
            code="6002",
            name_ar="مصروف فرعي ب",
            kind=ChartOfAccount.Kind.EXPENSE,
            parent=self.parent,
        )
        self.cash = get_account(self.company, "1000")

    def _budget(self, amount):
        BudgetLine.objects.filter(company=self.company, account=self.parent).delete()
        BudgetLine.objects.create(
            company=self.company,
            fiscal_year=self.fy,
            account=self.parent,
            month=1,
            amount=Decimal(amount),
        )

    def _entry(self, confirm=False):
        """مصروف ١٠٠ على الفرعي أ وتسوية دائنة ٨٠ على الفرعي ب (صافي ٢٠)."""
        return post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 1, 15),
            description="مصروف وتسوية على حسابين فرعيين",
            lines=[
                {"account": self.child_a, "debit": Decimal("100"), "credit": Decimal("0")},
                {"account": self.child_b, "debit": Decimal("0"), "credit": Decimal("80")},
                {"account": self.cash, "debit": Decimal("0"), "credit": Decimal("20")},
            ],
            confirm_negative_treasury=True,
            confirm_budget_overrun=confirm,
        )

    def test_credit_on_sibling_is_netted_before_the_parent_check(self):
        self._budget("20")

        # الصافي ٢٠ = السقف تمامًا: لا تجاوز، فلا تحذير.
        self._entry()

    def test_overrun_amount_is_measured_on_the_net(self):
        self._budget("10")

        with self.assertRaises(BudgetOverrunConfirmationRequired) as ctx:
            self._entry()

        warning = ctx.exception.warnings[0]
        self.assertEqual(warning["account_code"], "6000")
        self.assertEqual(warning["actual_before"], Decimal("0.00"))
        self.assertEqual(warning["actual_after"], Decimal("20.00"))
        # الفرق الحقيقي ٢٠ − ١٠ = ١٠؛ الحساب بالحركة الموجبة وحدها كان يعطي ٩٠.
        self.assertEqual(warning["overrun_amount"], Decimal("10.00"))

    def test_credit_only_entry_does_not_warn(self):
        self._budget("0")

        # قيد تسوية صافيه سالب: لا تحذير حتى مع سقف صفر.
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 1, 16),
            description="تسوية دائنة فقط",
            lines=[
                {"account": self.child_b, "debit": Decimal("0"), "credit": Decimal("80")},
                {"account": self.cash, "debit": Decimal("80"), "credit": Decimal("0")},
            ],
            confirm_negative_treasury=True,
            confirm_budget_overrun=False,
        )
