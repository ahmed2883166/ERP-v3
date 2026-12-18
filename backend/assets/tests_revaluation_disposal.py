"""سيناريو إعادة التقييم ثم الاستبعاد (fixes14).

أصل 100,000 يُعاد تقييمه إلى 120,000: الأصول وحقوق الملكية
+20,000 في احتياطي إعادة التقييم 3210، بلا إيراد تشغيلي.
عند الاستبعاد يتحول الاحتياطي للأرباح المرحلة 3200 ولا يبقى معلقًا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from assets.models import Asset, AssetCategory
from assets.services import (
    _depreciation_charge,
    acquire_asset_cash,
    dispose_asset,
    next_asset_code,
    record_revaluation,
    resolve_asset_accounts,
    reverse_disposal,
    seed_asset_categories,
)
from assets.tests_methods import gl_balance, make_company
from core.services import create_fiscal_year
from reports.services import balance_sheet, income_statement
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction


class RevaluationDisposalScenarioTests(TestCase):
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
        category = AssetCategory.objects.get(company=self.company, code="equipment")
        accounts = resolve_asset_accounts(self.company, category=category)
        day = datetime.date(2026, 2, 1)
        self.asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=category,
            code=next_asset_code(self.company),
            name_ar="معدة إعادة تقييم",
            acquisition_date=day,
            depreciation_start_date=day,
            original_cost=Decimal("100000"),
            base_cost=Decimal("100000"),
            salvage_value=Decimal("0"),
            useful_life_months=60,
            asset_account=accounts["asset_account"],
            accumulated_depreciation_account=accounts["accumulated_depreciation_account"],
            depreciation_expense_account=accounts["depreciation_expense_account"],
            disposal_gain_account=accounts["disposal_gain_account"],
            disposal_loss_account=accounts["disposal_loss_account"],
        )
        acquire_asset_cash(self.asset, self.cash.pk, user=self.user)
        self.asset.refresh_from_db()
        self.day = day

    def test_revaluation_reserve_then_disposal_transfers_to_retained(self):
        before = balance_sheet(self.company, self.day)
        income_before = income_statement(self.company, datetime.date(2026, 1, 1), self.day)

        record_revaluation(self.asset, new_book_value=Decimal("120000"), event_date=self.day, user=self.user)
        self.asset.refresh_from_db()
        self.assertEqual(self.asset.net_book_value, Decimal("120000"))
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("120000"))
        self.assertEqual(gl_balance(self.company, "3210"), Decimal("-20000"))

        after = balance_sheet(self.company, self.day)
        self.assertEqual(Decimal(after["assets"]) - Decimal(before["assets"]), Decimal("20000"))
        self.assertEqual(Decimal(after["equity"]) - Decimal(before["equity"]), Decimal("20000"))
        self.assertTrue(after["balanced"])
        income_after = income_statement(self.company, datetime.date(2026, 1, 1), self.day)
        self.assertEqual(income_after["revenue"], income_before["revenue"])
        self.assertEqual(income_after["net_income"], income_before["net_income"])

        disposal = dispose_asset(
            self.asset,
            disposal_date=self.day,
            # proceeds follow the post-revaluation daily rate (120,000/60/28 = 71.43), item 5/8
            proceeds=Decimal("120000") - _depreciation_charge(self.asset, None, self.day, self.day),
            treasury_account_id=self.cash.pk,
            user=self.user,
        )
        self.assertEqual(disposal.gain, Decimal("0"))
        self.assertEqual(disposal.loss, Decimal("0"))
        # الاحتياطي لم يبقَ معلقًا: انتقل للأرباح المرحلة بلا قائمة دخل.
        self.assertEqual(gl_balance(self.company, "3210"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "3200"), Decimal("-20000"))
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("0"))
        final = balance_sheet(self.company, self.day)
        self.assertTrue(final["balanced"])
        self.assertEqual(final["equity"], after["equity"])

        # عكس الاستبعاد يعيد الاحتياطي كما كان.
        reverse_disposal(disposal, user=self.user)
        self.assertEqual(gl_balance(self.company, "3210"), Decimal("-20000"))
        self.assertEqual(gl_balance(self.company, "3200"), Decimal("0"))
