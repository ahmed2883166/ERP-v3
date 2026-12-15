"""fixes14 queued: مكوّن يبدأ إهلاكه قبل الأصل الرئيسي."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, seed_default_chart
from assets.models import Asset, AssetCategory, AssetComponent
from assets.serializers import AssetComponentSerializer
from assets.services import (
    acquire_asset_cash,
    dispose_component,
    due_depreciation,
    next_asset_code,
    post_partial_depreciation,
    resolve_asset_accounts,
    run_monthly_depreciation,
    seed_asset_categories,
)
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction


class EarlyComponentDepreciationTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        create_fiscal_year(self.company, 2026)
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

    def _asset_with_early_component(self):
        accounts = resolve_asset_accounts(self.company, category=self.category)
        asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=self.category,
            code=next_asset_code(self.company),
            name_ar="أصل بمكوّن مبكر",
            acquisition_date=datetime.date(2026, 1, 1),
            depreciation_start_date=datetime.date(2026, 7, 1),
            original_cost=Decimal("60000"),
            base_cost=Decimal("0"),
            salvage_value=Decimal("0"),
            useful_life_months=60,
            asset_account=accounts["asset_account"],
            accumulated_depreciation_account=accounts["accumulated_depreciation_account"],
            depreciation_expense_account=accounts["depreciation_expense_account"],
            disposal_gain_account=accounts["disposal_gain_account"],
            disposal_loss_account=accounts["disposal_loss_account"],
        )
        component = AssetComponent.objects.create(
            asset=asset,
            code="C1",
            name_ar="مكوّن مبكر",
            original_cost=Decimal("60000"),
            useful_life_months=60,
            depreciation_start_date=datetime.date(2026, 4, 1),
        )
        acquire_asset_cash(asset, self.cash.pk, user=self.user)
        return Asset.objects.get(pk=asset.pk), component

    def test_monthly_run_and_due_check_use_component_start(self):
        asset, _component = self._asset_with_early_component()
        due = due_depreciation(self.company, datetime.date(2026, 4, 30))
        self.assertEqual(len(due), 1)
        self.assertEqual(due[0]["amount"], Decimal("1000.00"))
        for month in (4, 5, 6):
            result = run_monthly_depreciation(self.company, 2026, month, user=self.user)
            self.assertEqual(result["assets_posted"], 1, result)
            self.assertEqual(Decimal(result["total_amount"]), Decimal("1000.00"), result)
        asset.refresh_from_db()
        self.assertEqual(asset.accumulated_depreciation, Decimal("3000.00"))

    def test_partial_and_component_disposal_before_main_start(self):
        asset, component = self._asset_with_early_component()
        _entry, amount = post_partial_depreciation(
            asset, datetime.date(2026, 5, 31), user=self.user, component=component
        )
        self.assertEqual(amount, Decimal("2000.00"))
        disposal = dispose_component(asset, component, datetime.date(2026, 5, 31), Decimal("0"), user=self.user)
        self.assertEqual(disposal.accumulated_depreciation, Decimal("2000.00"))

    def test_component_start_before_acquisition_rejected(self):
        asset, _component = self._asset_with_early_component()
        serializer = AssetComponentSerializer(
            data={
                "asset": asset.pk,
                "code": "C2",
                "name_ar": "مكوّن خاطئ",
                "original_cost": "1000",
                "useful_life_months": 12,
                "depreciation_start_date": "2025-12-31",
            }
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("depreciation_start_date", serializer.errors)
