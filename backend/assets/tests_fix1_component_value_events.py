"""دفعة 1 — أصل مكوّنات كاملًا: حدث القيمة على مكوّن لا على أساسي صفري.

أصل 300,000 موزعة كلها على مكوّناته: اضمحلال بلا اختيار مكوّن كان يُرفض
بقيمة دفترية صفر، وإعادة تقييم إلى 330,000 بلا مكوّن كانت تخلق جزءًا
أساسيًا جديدًا فوق المكوّنات فتصير التكلفة 630,000. الآن الخدمة ترفض
الوحدة الأساسية الصفرية عند وجود مكوّنات نشطة، والشاشة تختار المكوّن.
"""

import datetime
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from accounting.services import get_account, seed_default_chart
from assets.models import Asset, AssetAdjustment, AssetCategory, AssetComponent
from assets.services import (
    acquire_asset_cash,
    next_asset_code,
    record_impairment,
    record_revaluation,
    resolve_asset_accounts,
    seed_asset_categories,
)
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction

EVENT = datetime.date(2026, 1, 31)


class ComponentOnlyAssetValueEventTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin",
            password="test-pass-123",
            role=User.Role.ADMIN,
            company=self.company,
            branch=self.branch,
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
        create_fiscal_year(self.company, 2026)
        if timezone.localdate().year != 2026:
            create_fiscal_year(self.company, timezone.localdate().year)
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
        self.asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=category,
            code=next_asset_code(self.company),
            name_ar="خط إنتاج مكوّنات",
            acquisition_date=datetime.date(2026, 1, 1),
            depreciation_start_date=datetime.date(2026, 1, 1),
            original_cost=Decimal("300000"),
            base_cost=Decimal("0"),
            salvage_value=Decimal("0"),
            useful_life_months=60,
            depreciation_method="STRAIGHT_LINE",
            asset_account=accounts["asset_account"],
            accumulated_depreciation_account=accounts["accumulated_depreciation_account"],
            depreciation_expense_account=accounts["depreciation_expense_account"],
            disposal_gain_account=accounts["disposal_gain_account"],
            disposal_loss_account=accounts["disposal_loss_account"],
        )
        self.comp_a = AssetComponent.objects.create(
            asset=self.asset,
            code="C1",
            name_ar="محرك",
            original_cost=Decimal("180000"),
            salvage_value=Decimal("0"),
            useful_life_months=60,
        )
        self.comp_b = AssetComponent.objects.create(
            asset=self.asset,
            code="C2",
            name_ar="هيكل",
            original_cost=Decimal("120000"),
            salvage_value=Decimal("0"),
            useful_life_months=60,
        )
        acquire_asset_cash(self.asset, self.cash.pk, user=self.user)
        self.asset.refresh_from_db()

    def test_impairment_without_component_is_refused(self):
        with self.assertRaisesMessage(ValueError, "اختر المكوّن"):
            record_impairment(self.asset, amount=Decimal("30000"), event_date=EVENT, user=self.user)
        self.assertFalse(AssetAdjustment.objects.filter(asset=self.asset).exists())

    def test_revaluation_without_component_does_not_double_cost(self):
        with self.assertRaisesMessage(ValueError, "اختر المكوّن"):
            record_revaluation(self.asset, new_book_value=Decimal("330000"), event_date=EVENT, user=self.user)
        self.asset.refresh_from_db()
        self.assertEqual(self.asset.original_cost, Decimal("300000.00"))
        self.assertEqual(self.asset.base_cost, Decimal("0.00"))
        self.assertFalse(AssetAdjustment.objects.filter(asset=self.asset).exists())

    def test_impairment_on_component_works(self):
        adjustment = record_impairment(
            self.asset,
            amount=Decimal("30000"),
            event_date=EVENT,
            user=self.user,
            component=self.comp_a,
        )
        self.assertEqual(adjustment.component_id, self.comp_a.pk)
        self.asset.refresh_from_db()
        self.assertEqual(self.asset.original_cost, Decimal("300000.00"))
        self.assertEqual(self.asset.base_cost, Decimal("0.00"))

    def test_revaluation_on_component_works_without_doubling(self):
        adjustment = record_revaluation(
            self.asset,
            new_book_value=Decimal("132000"),
            event_date=EVENT,
            user=self.user,
            component=self.comp_b,
        )
        self.assertEqual(adjustment.component_id, self.comp_b.pk)
        self.asset.refresh_from_db()
        self.comp_b.refresh_from_db()
        # الزيادة 12,000 على المكوّن وحده: الإجمالي 312,000 لا 630,000.
        self.assertEqual(self.comp_b.original_cost, Decimal("132000.00"))
        self.assertEqual(self.asset.original_cost, Decimal("312000.00"))
        self.assertEqual(self.asset.base_cost, Decimal("0.00"))
