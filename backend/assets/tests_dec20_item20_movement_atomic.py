"""٢٠ — إكمال نقل الأصل ذرّي: لا أصل متنقل بلا قيد.

كان `complete_asset_movement` يحفظ فرع الأصل أولًا ثم يرحّل قيد التحويل
بلا معاملة، ففشل القيد (فترة مقفلة، حساب ناقص) يترك الأصل على الفرع
الجديد في السجل و1400/1410 على الفرع القديم في الدفتر.
"""

import datetime
from decimal import Decimal
from unittest import mock

from django.test import TestCase

from accounting.services import effective_journal_lines, get_account
from assets.models import Asset, AssetCategory, AssetMovement
from assets.services import (
    acquire_asset_cash,
    complete_asset_movement,
    create_asset_movement,
    next_asset_code,
    resolve_asset_accounts,
    seed_asset_categories,
)
from assets.tests_methods import make_company
from core.models import Branch
from core.services import create_fiscal_year
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction

D = Decimal


def branch_balance(company, code, branch):
    lines = effective_journal_lines(company).filter(account__code=code, branch=branch)
    return sum((line.debit - line.credit for line in lines), D("0"))


class MovementAtomicityTests(TestCase):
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
            amount=D("500000"),
            transaction_date=datetime.date(2026, 1, 1),
            description="تمويل",
        )
        seed_asset_categories(self.company)
        self.category = AssetCategory.objects.get(company=self.company, code="equipment")
        accounts = resolve_asset_accounts(self.company, category=self.category)
        asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=self.category,
            code=next_asset_code(self.company),
            name_ar="معدة نقل",
            acquisition_date=datetime.date(2026, 1, 1),
            depreciation_start_date=datetime.date(2026, 1, 1),
            original_cost=D("120000"),
            base_cost=D("120000"),
            salvage_value=D("0"),
            useful_life_months=60,
            asset_account=accounts["asset_account"],
            accumulated_depreciation_account=accounts["accumulated_depreciation_account"],
            depreciation_expense_account=accounts["depreciation_expense_account"],
            disposal_gain_account=accounts["disposal_gain_account"],
            disposal_loss_account=accounts["disposal_loss_account"],
        )
        acquire_asset_cash(asset, self.cash.pk, user=self.user)
        self.asset = Asset.objects.get(pk=asset.pk)

    def _movement(self):
        return create_asset_movement(
            self.company,
            self.asset,
            to_branch=self.other,
            movement_date=datetime.date(2026, 2, 1),
            reason="نقل بين الفرعين",
            user=self.user,
        )

    def test_journal_failure_leaves_the_asset_on_its_old_branch(self):
        movement = self._movement()
        with mock.patch(
            "assets.services._post_asset_branch_transfer",
            side_effect=RuntimeError("الفترة مقفلة"),
        ):
            with self.assertRaisesMessage(RuntimeError, "الفترة مقفلة"):
                complete_asset_movement(movement, user=self.user)

        self.asset.refresh_from_db()
        movement.refresh_from_db()
        # لا نصف نقل: الأصل على فرعه القديم، والنقل ما زال مفتوحًا.
        self.assertEqual(self.asset.branch_id, self.branch.pk)
        self.assertEqual(movement.status, AssetMovement.Status.OPEN)
        self.assertEqual(branch_balance(self.company, "1400", self.branch), D("120000"))
        self.assertEqual(branch_balance(self.company, "1400", self.other), D("0"))

        # ومسار النجاح بعد ذلك يكمّل النقل كاملًا.
        complete_asset_movement(movement, user=self.user)
        self.asset.refresh_from_db()
        movement.refresh_from_db()
        self.assertEqual(self.asset.branch_id, self.other.pk)
        self.assertEqual(movement.status, AssetMovement.Status.COMPLETED)
        self.assertEqual(branch_balance(self.company, "1400", self.branch), D("0"))
        self.assertEqual(branch_balance(self.company, "1400", self.other), D("120000"))
