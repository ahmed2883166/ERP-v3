"""العمر المتبقي شهورًا صحيحة — قرار 2026-12-20.

قسط الإهلاك الشهري يُقسم على فترات شهرية كاملة، لا على عمر كسري: الكسر
لا يُقفل أبدًا ويربك مطابقة جدول الإهلاك لعدد الفترات المرحّلة. الاختبار
هنا من أصعب حالة: اقتناء في نص الشهر ثم تحسين لاحق في نص الشهر، والمجموع
لازم يقفل على القيمة القابلة للإهلاك بالقرش.
"""

import datetime
from decimal import Decimal

from django.db.models import Sum
from django.test import TestCase

from accounting.services import get_account
from assets.models import Asset, AssetCategory, AssetDepreciation
from assets.services import (
    acquire_asset_via_invoice,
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


class WholeMonthRemainingLifeTests(TestCase):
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

    def test_mid_month_acquisition_with_later_improvement_closes_to_the_piaster(self):
        accounts = resolve_asset_accounts(self.company, category=self.category)
        asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=self.category,
            code=next_asset_code(self.company),
            name_ar="معدة اقتناء نص الشهر",
            acquisition_date=datetime.date(2020, 1, 17),
            depreciation_start_date=datetime.date(2020, 1, 17),
            original_cost=Decimal("120000"),
            base_cost=Decimal("120000"),
            salvage_value=Decimal("0"),
            useful_life_months=60,
            depreciation_method="STRAIGHT_LINE",
            asset_account=accounts["asset_account"],
            accumulated_depreciation_account=accounts["accumulated_depreciation_account"],
            depreciation_expense_account=accounts["depreciation_expense_account"],
            disposal_gain_account=accounts["disposal_gain_account"],
            disposal_loss_account=accounts["disposal_loss_account"],
        )
        # اقتناء بفاتورة في نص الشهر (نفس مسار الشراء الفعلي).
        acquire_asset_via_invoice(
            asset,
            supplier=self.supplier,
            amount=Decimal("120000"),
            invoice_date=datetime.date(2020, 1, 17),
            user=self.user,
        )
        asset = Asset.objects.get(pk=asset.pk)
        # تحسين لاحق في نص شهر داخل العمر: يقسم الشهر ويغيّر الأساس.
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

        for year in range(2020, 2026):
            for month in range(1, 13):
                run_monthly_depreciation(self.company, year, month, user=self.user)

        # قسط الشهر التالي للتحسين على عمر صحيح لا كسري: من 2020-01-17 إلى
        # 2021-06-25 منقضى 17.27 شهرًا ⇒ المتبقي 43 شهرًا (لا 42.73).
        # القسط 2721.68، وعلى العمر الكسري القديم كان 2738.66 — هذا السطر
        # هو الفرق بين الطريقتين في هذا السيناريو.
        july = AssetDepreciation.objects.get(asset=asset, period_date=datetime.date(2021, 7, 31))
        self.assertEqual(july.amount, Decimal("2721.68"))

        total = AssetDepreciation.objects.filter(asset=asset).aggregate(total=Sum("amount"))["total"]
        self.assertEqual(total, depreciable)
        asset.refresh_from_db()
        self.assertEqual(asset.accumulated_depreciation, depreciable)
        self.assertEqual(asset.net_book_value, Decimal("0.00"))
