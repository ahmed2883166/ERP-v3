"""اختبارات fixes12a — الأصول الثابتة.

1. التكلفة التاريخية بتاريخ الحدث: فاتورة يناير 70000 وفاتورة
   إضافية أبريل 50000، فاضمحلال مؤرخ 31 مارس يُحسب على 70000
   ناقص إهلاك يناير-مارس، لا على 120000.
2. عكس الاستبعاد بقيد عكسي وإعادة الحالة،
   مع منع العكس عند حركات لاحقة، ومطابقة السجل مع 1400/1410.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from assets.models import Asset, AssetCategory, AssetComponent
from assets.services import (
    acquire_asset_cash,
    acquire_asset_via_invoice,
    dispose_asset,
    dispose_component,
    next_asset_code,
    record_impairment,
    resolve_asset_accounts,
    reverse_disposal,
    run_monthly_depreciation,
    seed_asset_categories,
)
from assets.tests_methods import gl_balance, make_company
from core.services import create_fiscal_year
from partners.models import Supplier
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction


class Fixes12aAssetsTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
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
        self.supplier = Supplier.objects.create(company=self.company, name="مورّد المعدات")

    def _asset(self, cost="120000", base=None, life=60):
        accounts = resolve_asset_accounts(self.company, category=self.category)
        return Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=self.category,
            code=next_asset_code(self.company),
            name_ar="معدة اختبار",
            acquisition_date=datetime.date(2026, 1, 1),
            depreciation_start_date=datetime.date(2026, 1, 1),
            original_cost=Decimal(cost),
            base_cost=Decimal(base if base is not None else cost),
            salvage_value=Decimal("0"),
            useful_life_months=life,
            depreciation_method="STRAIGHT_LINE",
            asset_account=accounts["asset_account"],
            accumulated_depreciation_account=accounts["accumulated_depreciation_account"],
            depreciation_expense_account=accounts["depreciation_expense_account"],
            disposal_gain_account=accounts["disposal_gain_account"],
            disposal_loss_account=accounts["disposal_loss_account"],
        )

    def _cash_asset(self, cost="120000", base=None):
        asset = self._asset(cost=cost, base=base)
        acquire_asset_cash(asset, self.cash.pk, user=self.user)
        return Asset.objects.get(pk=asset.pk)

    def _component_asset(self):
        asset = self._asset(cost="120000", base="0")
        comp_a = AssetComponent.objects.create(
            asset=asset, code="A", name_ar="مكوّن أ", original_cost=Decimal("60000"), useful_life_months=60
        )
        comp_b = AssetComponent.objects.create(
            asset=asset, code="B", name_ar="مكوّن ب", original_cost=Decimal("60000"), useful_life_months=60
        )
        acquire_asset_cash(asset, self.cash.pk, user=self.user)
        return Asset.objects.get(pk=asset.pk), comp_a, comp_b

    # ---------------------------------------------------------- بند 1
    def test_impairment_before_later_invoice_uses_historical_cost(self):
        # فاتورة يناير 70000، إهلاك يناير-أبريل، فاتورة إضافية
        # أبريل 50000. القيمة التاريخية 31 مارس = 70000 − 3500.01
        # = 66499.99؛ اضمحلال 70000 كان سيمر على أساس 120000
        # ويجب أن يُرفض الآن.
        asset = self._asset(cost="70000")
        acquire_asset_via_invoice(
            asset,
            supplier=self.supplier,
            amount=Decimal("70000"),
            invoice_date=datetime.date(2026, 1, 1),
            user=self.user,
        )
        for month in (1, 2, 3):
            run_monthly_depreciation(self.company, 2026, month, user=self.user)
        acquire_asset_via_invoice(
            asset,
            supplier=self.supplier,
            amount=Decimal("50000"),
            invoice_date=datetime.date(2026, 4, 1),
            user=self.user,
        )
        run_monthly_depreciation(self.company, 2026, 4, user=self.user)
        asset.refresh_from_db()
        self.assertEqual(asset.original_cost, Decimal("120000"))
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("120000"))
        with self.assertRaises(ValueError):
            record_impairment(asset, amount=Decimal("70000"), event_date=datetime.date(2026, 3, 31), user=self.user)
        record_impairment(asset, amount=Decimal("10000"), event_date=datetime.date(2026, 3, 31), user=self.user)
        asset.refresh_from_db()
        # السجل يطابق الأستاذ بعد الاضمحلال وإعادة حساب قسط أبريل.
        self.assertEqual(asset.original_cost, Decimal("120000"))
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("120000"))
        self.assertEqual(gl_balance(self.company, "1410"), -asset.accumulated_depreciation)
        self.assertEqual(asset.net_book_value, Decimal("120000") - asset.accumulated_depreciation)

    # ---------------------------------------------------------- بند 2
    def test_reverse_whole_disposal_restores_asset_and_gl(self):
        asset = self._cash_asset()
        run_monthly_depreciation(self.company, 2026, 1, user=self.user)
        self.cash.refresh_from_db()
        cash_before = self.cash.current_balance
        disposal = dispose_asset(
            asset,
            disposal_date=datetime.date(2026, 1, 31),
            proceeds=Decimal("100000"),
            treasury_account_id=self.cash.pk,
            user=self.user,
        )
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "1410"), Decimal("0"))
        reverse_disposal(disposal, user=self.user)
        asset.refresh_from_db()
        disposal.refresh_from_db()
        self.cash.refresh_from_db()
        self.assertEqual(asset.status, Asset.Status.ACTIVE)
        self.assertIsNone(asset.disposed_at)
        self.assertTrue(disposal.is_reversed)
        self.assertIsNotNone(disposal.reversal_journal)
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("120000"))
        self.assertEqual(gl_balance(self.company, "1410"), Decimal("-2000"))
        self.assertEqual(asset.accumulated_depreciation, Decimal("2000"))
        self.assertEqual(self.cash.current_balance, cash_before)
        with self.assertRaises(ValueError):
            reverse_disposal(disposal, user=self.user)

    def test_reverse_component_disposal_restores_cost_total(self):
        asset, comp_a, _comp_b = self._component_asset()
        run_monthly_depreciation(self.company, 2026, 1, user=self.user)
        disposal = dispose_component(
            asset, comp_a, disposal_date=datetime.date(2026, 1, 31), proceeds=Decimal("0"), user=self.user
        )
        asset.refresh_from_db()
        self.assertEqual(asset.original_cost, Decimal("60000"))
        reverse_disposal(disposal, user=self.user)
        asset.refresh_from_db()
        comp_a.refresh_from_db()
        self.assertEqual(comp_a.status, AssetComponent.Status.ACTIVE)
        self.assertEqual(asset.original_cost, Decimal("120000"))
        asset.check_cost_consistent()
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("120000"))
        self.assertEqual(gl_balance(self.company, "1410"), -asset.accumulated_depreciation)
