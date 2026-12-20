"""بند ١٦٦ (٢٠ ديسمبر ٢٠٢٦) — حارس الموازنة على المصروف **والأصول**.

الحارس كان مفلترًا على `kind == "expense"` وحده، فسطر موازنة على حساب أصول
لا يحمي شيئًا — وشراء أصل أكبر من موازنته يمرّ بلا تحذير.

القرار: الحارس يغطي المصروف والأصول، ولا يغطي الإيراد (مستهدف لا سقف صرف)
ولا الالتزام/حقوق الملكية (ليست صرفًا).

والأهم: **أساس المقارنة يختلف**. المصروف سقفه حركة الشهر، والأصل سقفه
**الرصيد الختامي** — نفس أساس التقرير. لو قيس الأصل بالحركة، كل شراء أصل
(٨٠٬٠٠٠ مقابل سقف ٥٠٬٠٠٠ ورصيد ١٠٠٬٠٠٠ تحت السقف) كان يطلع تحذيرًا وهميًا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.models import ChartOfAccount
from accounting.services import BudgetOverrunConfirmationRequired, get_account, post_journal
from budgets.models import BudgetLine
from budgets.tests import make_company
from core.services import create_fiscal_year


class AssetBudgetGuardTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.fy = create_fiscal_year(self.company, 2026)
        self.asset = ChartOfAccount.objects.create(
            company=self.company, code="1599", name_ar="أصول ثابتة — اختبار", kind=ChartOfAccount.Kind.ASSET
        )
        self.cash = get_account(self.company, "1000")
        self.expense = get_account(self.company, "6000")
        BudgetLine.objects.create(
            company=self.company,
            fiscal_year=self.fy,
            account=self.asset,
            month=1,
            amount=Decimal("100000"),
        )

    def _purchase(self, amount, day=15, month=1, confirm=False):
        return post_journal(
            company=self.company,
            entry_date=datetime.date(2026, month, day),
            description="شراء أصل",
            lines=[
                {"account": self.asset, "debit": Decimal(amount), "credit": Decimal("0")},
                {"account": self.cash, "debit": Decimal("0"), "credit": Decimal(amount)},
            ],
            confirm_negative_treasury=True,
            confirm_budget_overrun=confirm,
        )

    def test_purchase_within_the_asset_budget_passes(self):
        self._purchase("60000")

    def test_purchase_above_the_asset_budget_is_warned(self):
        self._purchase("60000")

        with self.assertRaises(BudgetOverrunConfirmationRequired) as ctx:
            self._purchase("50000")

        warning = ctx.exception.warnings[0]
        self.assertEqual(warning["account_code"], "1599")
        self.assertEqual(warning["budget_amount"], Decimal("100000.00"))
        self.assertEqual(warning["actual_before"], Decimal("60000.00"))
        self.assertEqual(warning["actual_after"], Decimal("110000.00"))
        self.assertEqual(warning["basis_ar"], "الرصيد الختامي")

    def test_asset_budget_is_a_balance_not_a_movement(self):
        """موازنة الشهر ٥٠٬٠٠٠، رصيد سابق ٣٠٬٠٠٠، وشراء ٣٠٬٠٠٠ هذا الشهر.

        بالحركة (٣٠٬٠٠٠ ≤ ٥٠٬٠٠٠) كان يمرّ بلا تحذير؛ وبالرصيد الختامي
        (٦٠٬٠٠٠ > ٥٠٬٠٠٠) يجب أن يحذّر — وهو أساس التقرير نفسه.
        """
        BudgetLine.objects.filter(company=self.company, account=self.asset).update(month=2, amount=Decimal("50000"))
        # رصيد سابق: شراء في الشهر الأول (لا سطر موازنة له، فلا فحص).
        self._purchase("30000", month=1, day=10)

        with self.assertRaises(BudgetOverrunConfirmationRequired) as ctx:
            self._purchase("30000", month=2, day=10, confirm=False)

        warning = ctx.exception.warnings[0]
        self.assertEqual(warning["month"], 2)
        self.assertEqual(warning["actual_before"], Decimal("30000.00"))
        self.assertEqual(warning["actual_after"], Decimal("60000.00"))

    def test_asset_disposal_is_not_an_overrun(self):
        self._purchase("90000", confirm=True)
        # استبعاد/بيع أصل: دائن على الأصل ينقص الرصيد فلا تحذير.
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 1, 20),
            description="بيع أصل",
            lines=[
                {"account": self.cash, "debit": Decimal("20000"), "credit": Decimal("0")},
                {"account": self.asset, "debit": Decimal("0"), "credit": Decimal("20000")},
            ],
            confirm_negative_treasury=True,
            confirm_budget_overrun=False,
        )

    def test_revenue_budget_does_not_warn(self):
        revenue = get_account(self.company, "4100")
        BudgetLine.objects.create(
            company=self.company,
            fiscal_year=self.fy,
            account=revenue,
            month=1,
            amount=Decimal("1000"),
        )
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 1, 15),
            description="إيراد فوق المستهدف",
            lines=[
                {"account": self.cash, "debit": Decimal("5000"), "credit": Decimal("0")},
                {"account": revenue, "debit": Decimal("0"), "credit": Decimal("5000")},
            ],
            confirm_negative_treasury=True,
            confirm_budget_overrun=False,
        )

    def test_liability_budget_does_not_warn(self):
        liability = ChartOfAccount.objects.create(
            company=self.company, code="2199", name_ar="التزام اختبار", kind=ChartOfAccount.Kind.LIABILITY
        )
        BudgetLine.objects.create(
            company=self.company,
            fiscal_year=self.fy,
            account=liability,
            month=1,
            amount=Decimal("1000"),
        )
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 1, 15),
            description="التزام فوق السطر",
            lines=[
                {"account": self.expense, "debit": Decimal("5000"), "credit": Decimal("0")},
                {"account": liability, "debit": Decimal("0"), "credit": Decimal("5000")},
            ],
            confirm_negative_treasury=True,
            confirm_budget_overrun=False,
        )

    def test_expense_guard_is_unchanged(self):
        BudgetLine.objects.create(
            company=self.company,
            fiscal_year=self.fy,
            account=self.expense,
            month=1,
            amount=Decimal("100"),
        )

        with self.assertRaises(BudgetOverrunConfirmationRequired) as ctx:
            post_journal(
                company=self.company,
                entry_date=datetime.date(2026, 1, 15),
                description="مصروف فوق الموازنة",
                lines=[
                    {"account": self.expense, "debit": Decimal("250"), "credit": Decimal("0")},
                    {"account": self.cash, "debit": Decimal("0"), "credit": Decimal("250")},
                ],
                confirm_negative_treasury=True,
                confirm_budget_overrun=False,
            )

        self.assertEqual(ctx.exception.warnings[0]["basis_ar"], "حركة الشهر")
