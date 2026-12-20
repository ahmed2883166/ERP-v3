"""AST-4: نقل الأصل بين فرعين بلا قيد كان يترك 1400/1410 على الفرع القديم.

الميزانية الفرعية تُبنى من سطور القيود بوسم الفرع، فنقل السجل وحده يعني:
الفرع القديم يحمل أصلًا لم يعد عنده، والجديد يستخدم أصلًا لا يظهر في
ميزانيته. القيد ينقل التكلفة والمجمع معًا، و«جاري بين الفروع» (1900)
يوازن كل فرع على حدة كما في تحويل المخازن.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import effective_journal_lines, get_account
from assets.models import Asset, AssetCategory
from assets.services import (
    acquire_asset_cash,
    complete_asset_movement,
    create_asset_movement,
    next_asset_code,
    resolve_asset_accounts,
    run_monthly_depreciation,
    seed_asset_categories,
)
from assets.tests_methods import make_company
from core.models import Branch
from core.services import create_fiscal_year
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction


def branch_balance(company, code, branch):
    lines = effective_journal_lines(company).filter(account__code=code, branch=branch)
    debit = sum((line.debit for line in lines), Decimal("0"))
    credit = sum((line.credit for line in lines), Decimal("0"))
    return debit - credit


class BranchTransferJournalTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2026)
        self.other = Branch.objects.create(company=self.company, name="فرع ثانٍ")
        self.cash = TreasuryAccount.objects.create(
            company=self.company,
            name="الصندوق",
            kind=TreasuryAccount.Kind.CASH,
            account=get_account(self.company, "1000"),
        )
        post_treasury_transaction(
            company=self.company,
            treasury_account=self.cash,
            kind="RECEIPT",
            amount=Decimal("500000"),
            transaction_date=datetime.date(2026, 1, 1),
            description="تمويل",
        )
        seed_asset_categories(self.company)
        self.category = AssetCategory.objects.get(company=self.company, code="equipment")

    def _asset(self):
        accounts = resolve_asset_accounts(self.company, category=self.category)
        asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=self.category,
            code=next_asset_code(self.company),
            name_ar="معدة نقل",
            acquisition_date=datetime.date(2026, 1, 1),
            depreciation_start_date=datetime.date(2026, 1, 1),
            original_cost=Decimal("120000"),
            base_cost=Decimal("120000"),
            salvage_value=Decimal("0"),
            useful_life_months=60,
            asset_account=accounts["asset_account"],
            accumulated_depreciation_account=accounts["accumulated_depreciation_account"],
            depreciation_expense_account=accounts["depreciation_expense_account"],
            disposal_gain_account=accounts["disposal_gain_account"],
            disposal_loss_account=accounts["disposal_loss_account"],
        )
        acquire_asset_cash(asset, self.cash.pk, user=self.user)
        return Asset.objects.get(pk=asset.pk)

    def test_completing_a_branch_transfer_moves_the_gl_balance(self):
        asset = self._asset()
        run_monthly_depreciation(self.company, 2026, 1, user=self.user)
        asset.refresh_from_db()
        self.assertEqual(branch_balance(self.company, "1400", self.branch), Decimal("120000"))
        self.assertEqual(branch_balance(self.company, "1410", self.branch), Decimal("-2000"))

        movement = create_asset_movement(
            self.company,
            asset,
            to_branch=self.other,
            movement_date=datetime.date(2026, 2, 1),
            reason="نقل بين الفرعين",
            user=self.user,
        )
        complete_asset_movement(movement, user=self.user)
        asset.refresh_from_db()
        self.assertEqual(asset.branch_id, self.other.pk)

        # الفرع القديم خرج من ميزانيته، والجديد دخل بها — بلا تغيير في إجمالي الشركة.
        self.assertEqual(branch_balance(self.company, "1400", self.branch), Decimal("0"))
        self.assertEqual(branch_balance(self.company, "1400", self.other), Decimal("120000"))
        self.assertEqual(branch_balance(self.company, "1410", self.branch), Decimal("0"))
        self.assertEqual(branch_balance(self.company, "1410", self.other), Decimal("-2000"))
        self.assertEqual(branch_balance(self.company, "1900", self.branch), Decimal("118000"))
        self.assertEqual(branch_balance(self.company, "1900", self.other), Decimal("-118000"))
        self.assertEqual(branch_balance(self.company, "1400", None) + Decimal("0"), Decimal("0"))
