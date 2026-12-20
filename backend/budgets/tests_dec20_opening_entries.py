"""قيود افتتاحية لا تدخل «فعلي» حساب الأداء في تقرير الموازنة (BG-14).

افتتاحي على حساب مصروف/إيراد ليس أداء سنة: إدخاله في المقارنة يجعل فعلي
السنة رقمًا افتتاحيًا فتظهر انحرافات وهمية. أما حساب الميزانية (أصل/خصم/
حقوق) فسقفه رصيد مستهدف، والافتتاحي جزء من الرصيد فيبقى.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, post_journal
from budgets.models import BudgetLine
from budgets.services import budget_vs_actual
from budgets.tests import make_company
from core.services import create_fiscal_year


class BudgetOpeningEntriesTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.fy = create_fiscal_year(self.company, 2026)
        self.expense = get_account(self.company, "6000")
        self.cash = get_account(self.company, "1000")

    def _post(self, account, amount, source_type, day=15):
        return post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 3, day),
            description=f"قيد {source_type}",
            lines=[
                {"account": account, "debit": Decimal(amount), "credit": Decimal("0")},
                {"account": self.cash, "debit": Decimal("0"), "credit": Decimal(amount)},
            ],
            source_type=source_type,
            source_id=f"opening-{source_type}-{amount}",
            confirm_negative_treasury=True,
            confirm_budget_overrun=True,
        )

    def test_opening_entry_is_not_counted_in_expense_actual(self):
        BudgetLine.objects.create(
            company=self.company, fiscal_year=self.fy, account=self.expense, month=3, amount=Decimal("500")
        )
        # افتتاحي كبير على حساب مصروف + حركة حقيقية صغيرة.
        self._post(self.expense, "2000000", "opening")
        self._post(self.expense, "100", "manual")

        report = budget_vs_actual(self.company, self.fy)
        row = next(r for r in report["rows"] if r["account_code"] == self.expense.code)

        # الفعلي = الحركة الحقيقية وحدها (١٠٠)، لا ٢٬٠٠٠٬١٠٠.
        self.assertEqual(row["actual"], "100.00")
        self.assertEqual(row["budgeted"], "500.00")

    def test_balance_account_actual_is_untouched_by_the_exclusion(self):
        # الاستبعاد لحساب الأداء وحده: حساب الميزانية (نقدية) يبقى يُقاس
        # بحركته كما كان — الحارس لا يشيل بيانات صحيحة.
        BudgetLine.objects.create(
            company=self.company, fiscal_year=self.fy, account=self.cash, month=3, amount=Decimal("1000")
        )
        # النقدية مدينة والمصروف دائن: لو كان الطرفان النقدية لكان الصافي صفرًا.
        post_journal(
            company=self.company,
            entry_date=datetime.date(2026, 3, 16),
            description="حركة نقدية",
            lines=[
                {"account": self.cash, "debit": Decimal("400"), "credit": Decimal("0")},
                {"account": self.expense, "debit": Decimal("0"), "credit": Decimal("400")},
            ],
            source_type="manual",
            source_id="balance-movement",
            confirm_negative_treasury=True,
            confirm_budget_overrun=True,
        )

        report = budget_vs_actual(self.company, self.fy)
        row = next(r for r in report["rows"] if r["account_code"] == self.cash.code)

        self.assertEqual(row["actual"], "400.00")
