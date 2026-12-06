"""fixes11c بند 7 — أصل مكوّن بالكامل استُبعدت كل مكوناته.

units() تستبعد المكونات المستبعدة فيصبح المجمع صفرًا، وكان
تقرير السجل يعرض NBV = التكلفة الأصلية رغم إقفال 1400/1410
في الدفتر. الآن NBV المستبعد صفر والمجمع التاريخي ظاهر،
والصف باقٍ بحالته وتاريخه خارج الإجماليات.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from assets.models import Asset, AssetCategory, AssetComponent
from assets.services import (
    acquire_asset_cash,
    dispose_asset,
    dispose_component,
    next_asset_code,
    register_report,
    resolve_asset_accounts,
    run_monthly_depreciation,
    seed_asset_categories,
)
from assets.tests_methods import gl_balance, make_company
from core.services import create_fiscal_year
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction


class FullyComponentDisposedAssetTests(TestCase):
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

    def _fully_component_asset(self):
        accounts = resolve_asset_accounts(self.company, category=self.category)
        asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=self.category,
            code=next_asset_code(self.company),
            name_ar="معدة مكوّنة",
            acquisition_date=datetime.date(2026, 1, 1),
            depreciation_start_date=datetime.date(2026, 1, 1),
            original_cost=Decimal("120000"),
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
        for i, cost in enumerate(("70000", "50000"), 1):
            AssetComponent.objects.create(
                asset=asset,
                code=f"C{i}",
                name_ar=f"مكوّن {i}",
                original_cost=Decimal(cost),
                salvage_value=Decimal("0"),
                useful_life_months=60,
            )
        acquire_asset_cash(asset, self.cash.pk, user=self.user)
        return Asset.objects.get(pk=asset.pk)

    def test_dispose_whole_fully_component_asset_nbv_zero(self):
        asset = self._fully_component_asset()
        run_monthly_depreciation(self.company, 2026, 1, user=self.user)
        dispose_asset(asset, disposal_date=datetime.date(2026, 1, 31), proceeds=Decimal("0"), user=self.user)
        asset.refresh_from_db()
        self.assertEqual(asset.status, Asset.Status.DISPOSED)
        # المجمع التاريخي (قسط يناير 120000/60) لا صفر، وNBV صفر.
        self.assertEqual(asset.accumulated_depreciation, Decimal("2000"))
        self.assertEqual(asset.net_book_value, Decimal("0"))
        report = register_report(self.company)
        self.assertEqual(len(report["rows"]), 1)
        row = report["rows"][0]
        self.assertEqual(row["status"], Asset.Status.DISPOSED)
        self.assertEqual(Decimal(row["original_cost"]), Decimal("120000"))
        self.assertEqual(Decimal(row["accumulated"]), Decimal("2000"))
        self.assertEqual(Decimal(row["net_book_value"]), Decimal("0"))
        self.assertEqual(Decimal(report["totals"]["cost"]), Decimal("0"))
        self.assertEqual(Decimal(report["totals"]["net_book_value"]), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "1410"), Decimal("0"))

    def test_dispose_each_component_retires_asset_nbv_zero(self):
        asset = self._fully_component_asset()
        run_monthly_depreciation(self.company, 2026, 1, user=self.user)
        for component in list(asset.components.all()):
            dispose_component(
                asset, component, disposal_date=datetime.date(2026, 1, 31), proceeds=Decimal("0"), user=self.user
            )
        asset.refresh_from_db()
        self.assertEqual(asset.status, Asset.Status.DISPOSED)
        self.assertEqual(asset.net_book_value, Decimal("0"))
        report = register_report(self.company)
        row = report["rows"][0]
        self.assertEqual(Decimal(row["net_book_value"]), Decimal("0"))
        self.assertEqual(Decimal(report["totals"]["cost"]), Decimal("0"))
        self.assertEqual(Decimal(report["totals"]["accumulated"]), Decimal("0"))
        self.assertEqual(Decimal(report["totals"]["net_book_value"]), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "1410"), Decimal("0"))
