"""دفعة إصلاح 3 — أصول-4: إكمال نقل فرع مؤرخ قبل أقساط إهلاك لاحقة.

نقل مؤرخ 1 فبراير يُكمل بعد قسط فبراير المرحّل على الفرع القديم كان
ينقل المجمع حتى 1 فبراير فقط، فيختلف مجمع الفرعين عن السجل بقسط.
الآن يُرفض الإكمال، والمسار: إلغاء النقل وإنشاء نقل بتاريخ بعد القسط.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from assets.models import Asset, AssetCategory, AssetMovement
from assets.services import (
    acquire_asset_cash,
    cancel_asset_movement,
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


class BackdatedBranchTransferTests(TestCase):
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
        category = AssetCategory.objects.get(company=self.company, code="equipment")
        accounts = resolve_asset_accounts(self.company, category=category)
        asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=category,
            code=next_asset_code(self.company),
            name_ar="معدة نقل مؤرخ",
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
        self.asset = Asset.objects.get(pk=asset.pk)

    def test_completion_after_later_depreciation_refused_then_new_movement_works(self):
        run_monthly_depreciation(self.company, 2026, 1, user=self.user)
        movement = create_asset_movement(
            self.company,
            self.asset,
            to_branch=self.other,
            movement_date=datetime.date(2026, 2, 1),
            reason="نقل بين الفرعين",
            user=self.user,
        )
        # قسط فبراير يُرحَّل على الفرع القديم قبل إكمال النقل.
        run_monthly_depreciation(self.company, 2026, 2, user=self.user)
        with self.assertRaisesMessage(ValueError, "قسط إهلاك مرحّل"):
            complete_asset_movement(movement, user=self.user)
        self.asset.refresh_from_db()
        movement.refresh_from_db()
        self.assertEqual(self.asset.branch_id, self.branch.pk)
        self.assertEqual(movement.status, AssetMovement.Status.OPEN)

        # المسار البديل: إلغاء وإنشاء نقل بتاريخ بعد آخر قسط.
        cancel_asset_movement(movement, user=self.user)
        new_movement = create_asset_movement(
            self.company,
            self.asset,
            to_branch=self.other,
            movement_date=datetime.date(2026, 3, 1),
            reason="نقل بعد قسط فبراير",
            user=self.user,
        )
        complete_asset_movement(new_movement, user=self.user)
        self.asset.refresh_from_db()
        self.assertEqual(self.asset.branch_id, self.other.pk)
