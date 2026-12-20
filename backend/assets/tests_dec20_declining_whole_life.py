"""مقام الإهلاك المتناقص شهور صحيحة — قرار 2026-12-20.

مقام المتناقص = العمر الكلي (المنقضي + المتبقي). كان المنقضي يُحسب كسرًا
بلا حارس اليوم، فيخرج المقام 59.47 شهرًا لأصل اقتُنِي في نص الشهر، ويختلف
معدل المتناقص عن عمر الأصل. الشرط الذي لا تنازل عنه: الجدول يظل يقفل على
التخريدية بالقرش — القسط الأخير يمتص فرق التقريب.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase

from accounting.services import get_account
from assets.models import Asset, AssetCategory, AssetDepreciation
from assets.services import (
    acquire_asset_via_invoice,
    change_asset_estimate,
    next_asset_code,
    resolve_asset_accounts,
    run_monthly_depreciation,
    seed_asset_categories,
)
from assets.tests_methods import make_company
from core.services import create_fiscal_year
from partners.models import Supplier
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction


class DecliningWholeLifeTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        for year in range(2020, 2026):
            create_fiscal_year(self.company, year)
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
            transaction_date=datetime.date(2020, 1, 17),
            description="تمويل",
        )
        seed_asset_categories(self.company)
        self.category = AssetCategory.objects.get(company=self.company, code="equipment")
        self.supplier = Supplier.objects.create(company=self.company, name="مورّد المعدات")

    def test_declining_schedule_closes_to_salvage_to_the_piaster(self):
        accounts = resolve_asset_accounts(self.company, category=self.category)
        asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=self.category,
            code=next_asset_code(self.company),
            name_ar="معدة متناقص نص الشهر",
            acquisition_date=datetime.date(2020, 1, 17),
            depreciation_start_date=datetime.date(2020, 1, 17),
            original_cost=Decimal("120000"),
            base_cost=Decimal("120000"),
            salvage_value=Decimal("0"),
            useful_life_months=60,
            depreciation_method=Asset.Method.DECLINING_BALANCE,
            declining_rate=Decimal("200"),
            asset_account=accounts["asset_account"],
            accumulated_depreciation_account=accounts["accumulated_depreciation_account"],
            depreciation_expense_account=accounts["depreciation_expense_account"],
            disposal_gain_account=accounts["disposal_gain_account"],
            disposal_loss_account=accounts["disposal_loss_account"],
        )
        acquire_asset_via_invoice(
            asset,
            supplier=self.supplier,
            amount=Decimal("120000"),
            invoice_date=datetime.date(2020, 1, 17),
            user=self.user,
        )
        asset = Asset.objects.get(pk=asset.pk)
        acquire_asset_via_invoice(
            asset,
            supplier=self.supplier,
            amount=Decimal("30000"),
            invoice_date=datetime.date(2021, 6, 25),
            user=self.user,
        )
        asset.refresh_from_db()
        depreciable = asset.original_cost - asset.salvage_value
        self.assertEqual(depreciable, Decimal("150000"))

        for year in range(2020, 2022):
            for month in range(1, 13):
                run_monthly_depreciation(self.company, year, month, user=self.user)
        # تغيير تقدير على أصل متناقص: هنا يظهر المقام المعدَّل (المنقضي +
        # المتبقي الجديد)، وهو المسار الذي كان يحسب المنقضي كسرًا.
        change_asset_estimate(
            asset,
            effective_date=datetime.date(2022, 3, 15),
            reason="مراجعة العمر الإنتاجي",
            new_remaining_life_months=36,
            user=self.user,
        )
        for year in range(2022, 2026):
            for month in range(1, 13):
                run_monthly_depreciation(self.company, year, month, user=self.user)

        # المقام بعد التغيير = المنقضي الكامل (25) + المتبقي الجديد (36) = 61،
        # لا 60.53. قسط أبريل 2022 = 2288.72، وعلى المقام الكسري كان 2290.90.
        april = AssetDepreciation.objects.get(asset=asset, period_date=datetime.date(2022, 4, 30))
        self.assertEqual(april.amount, Decimal("2288.72"))

        total = AssetDepreciation.objects.filter(asset=asset).aggregate(total=Sum("amount"))["total"]
        self.assertEqual(total, depreciable)
        asset.refresh_from_db()
        self.assertEqual(asset.accumulated_depreciation, depreciable)
        self.assertEqual(asset.net_book_value, Decimal("0.00"))
