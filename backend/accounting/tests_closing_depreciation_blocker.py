"""إقفال السنة ممنوع وإهلاك مستحق حتى نهايتها لم يُرحَّل.

السيناريو: إهلاك ديسمبر لم يُشغَّل، فلو أُقفلت السنة رفض حارس الفترة
المقفلة ترحيله بعدها — مصروف ناقص وربح زائد. فحص ما قبل الإقفال يجب
أن يمنع حتى يُشغَّل الإهلاك، ولا يمنع أصلًا مُهلَكًا بالكامل أو لم
يدخل الخدمة بعد.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.closing import close_fiscal_year, pre_close_check, preview_close
from accounting.services import get_account
from accounting.tests import make_company
from assets.models import Asset, AssetCategory
from assets.services import (
    acquire_asset_cash,
    next_asset_code,
    resolve_asset_accounts,
    run_monthly_depreciation,
    seed_asset_categories,
)
from core.services import create_fiscal_year
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction


class ClosingDepreciationBlockerTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.fy24 = create_fiscal_year(self.company, 2024)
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
            transaction_date=datetime.date(2024, 1, 1),
            description="تمويل",
        )
        seed_asset_categories(self.company)
        self.category = AssetCategory.objects.get(company=self.company, code="equipment")
        # الوراثة من الجذر (١٩ ديسمبر): تسجيل أصل يرفض فئة بلا حسابات، فتُربط هنا.
        self.category.asset_account = get_account(self.company, "1400")
        self.category.accumulated_depreciation_account = get_account(self.company, "1410")
        self.category.depreciation_expense_account = get_account(self.company, "6400")
        self.category.disposal_gain_account = get_account(self.company, "4210")
        self.category.disposal_loss_account = get_account(self.company, "6401")
        self.category.save()

    def _asset(self, *, start, cost="12000", life=12):
        accounts = resolve_asset_accounts(self.company, category=self.category)
        asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=self.category,
            code=next_asset_code(self.company),
            name_ar="معدة اختبار",
            acquisition_date=start,
            depreciation_start_date=start,
            original_cost=Decimal(cost),
            base_cost=Decimal(cost),
            salvage_value=Decimal("0"),
            useful_life_months=life,
            asset_account=accounts["asset_account"],
            accumulated_depreciation_account=accounts["accumulated_depreciation_account"],
            depreciation_expense_account=accounts["depreciation_expense_account"],
            disposal_gain_account=accounts["disposal_gain_account"],
            disposal_loss_account=accounts["disposal_loss_account"],
        )
        acquire_asset_cash(asset, self.cash.pk, user=self.user)
        return Asset.objects.get(pk=asset.pk)

    def test_december_depreciation_not_run_blocks_close_then_allowed(self):
        # دخل الخدمة أول ديسمبر: قسط ديسمبر 12000/12 = 1000 مستحق
        # حتى نهاية السنة ولم يُشغَّل إهلاكه الشهري.
        asset = self._asset(start=datetime.date(2024, 12, 1))

        blockers = pre_close_check(self.company, self.fy24)
        self.assertEqual([b["kind"] for b in blockers], ["depreciation_due"])
        self.assertEqual(blockers[0]["count"], 1)
        self.assertEqual(blockers[0]["items"][0]["label"], asset.code)
        self.assertEqual(blockers[0]["items"][0]["date"], "2024-12-31")
        self.assertIn("1000", blockers[0]["items"][0]["detail"])
        self.assertFalse(preview_close(self.company, self.fy24)["can_close"])
        with self.assertRaisesRegex(ValueError, "إهلاك مستحق"):
            close_fiscal_year(self.company, self.fy24, user=self.user)
        self.fy24.refresh_from_db()
        self.assertFalse(self.fy24.is_closed)

        result = run_monthly_depreciation(self.company, 2024, 12, user=self.user)
        self.assertEqual(result["errors"], [])
        self.assertEqual(Decimal(result["total_amount"]), Decimal("1000"))

        self.assertEqual(pre_close_check(self.company, self.fy24), [])
        fy, _entry = close_fiscal_year(self.company, self.fy24, user=self.user)
        self.assertTrue(fy.is_closed)

    def test_fully_depreciated_and_not_yet_in_service_do_not_block(self):
        # مُهلَك بالكامل في يناير (عمره شهر) فلا مستحق في ديسمبر،
        # وأصل يبدأ إهلاكه في السنة التالية فلم يدخل الخدمة بعد.
        self._asset(start=datetime.date(2024, 1, 1), life=1)
        run_monthly_depreciation(self.company, 2024, 1, user=self.user)
        create_fiscal_year(self.company, 2025)
        self._asset(start=datetime.date(2025, 1, 1))

        self.assertEqual(pre_close_check(self.company, self.fy24), [])
        fy, _entry = close_fiscal_year(self.company, self.fy24, user=self.user)
        self.assertTrue(fy.is_closed)
