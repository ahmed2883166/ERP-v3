"""٢١ — السجل يستثني الأصل الملغى من الإجماليات.

إلغاء الاقتناء يعكس قيد 1400 وحركة النقد ويوسم الأصل «ملغى»، لكن
`register_report` كان يستثني «مستبعد» وحده، فالأصل الملغى يبقى داخل
إجمالي التكلفة والمجمع والقيمة الدفترية — أصول بأصل غير موجود في الدفتر.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from assets.models import Asset, AssetCategory
from assets.services import (
    acquire_asset_cash,
    cancel_asset_acquisition,
    next_asset_code,
    register_report,
    resolve_asset_accounts,
    seed_asset_categories,
)
from assets.tests_methods import make_company
from core.services import create_fiscal_year
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction

D = Decimal


class RegisterExcludesCancelledAssetTests(TestCase):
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
            amount=D("500000"),
            transaction_date=datetime.date(2026, 1, 1),
            description="تمويل",
        )
        seed_asset_categories(self.company)
        self.category = AssetCategory.objects.get(company=self.company, code="equipment")

    def _asset(self, name):
        accounts = resolve_asset_accounts(self.company, category=self.category)
        asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=self.category,
            code=next_asset_code(self.company),
            name_ar=name,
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
        return Asset.objects.get(pk=asset.pk)

    def test_cancelled_asset_stays_in_rows_but_out_of_the_totals(self):
        kept = self._asset("معدة باقية")
        cancelled = self._asset("معدة ملغاة")
        cancel_asset_acquisition(cancelled, user=self.user)

        report = register_report(self.company)
        self.assertEqual(report["totals"]["cost"], "120000.00")
        self.assertEqual(report["totals"]["net_book_value"], "120000.00")

        rows = {row["id"]: row for row in report["rows"]}
        self.assertIn(cancelled.pk, rows)
        self.assertEqual(rows[cancelled.pk]["status"], Asset.Status.CANCELLED)
        self.assertIn(kept.pk, rows)
        self.assertEqual(rows[kept.pk]["status"], Asset.Status.ACTIVE)
