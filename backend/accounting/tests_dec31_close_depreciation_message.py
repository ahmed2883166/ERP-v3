"""رسالة مانع الإهلاك عند الإقفال تسمّي الشهر وتقول الخطوة التالية.

القرار (٣١ ديسمبر): رفض الإقفال وإهلاك شهر لم يُرحَّل سلوك صح، لكن
الرسالة القديمة «شغّل الإهلاك الشهري أولًا» لا تقول أي شهر ولا من أين
يبدأ المستخدم. الآن: العنوان يسمّي الشهور الناقصة، والتلميح يقول
«شغّل الإهلاك لشهور … ثم اقفل»، وكل صف يذكر آخر شهر مُرحَّل للأصل نفسه.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.closing import pre_close_check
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


class CloseDepreciationMessageTests(TestCase):
    def setUp(self):
        self.company, self.user = make_company()
        self.branch = self.company.branches.filter(is_main=True).first()
        self.fy = create_fiscal_year(self.company, 2024)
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

    def _depreciation_blocker(self):
        blockers = [b for b in pre_close_check(self.company, self.fy) if b["kind"] == "depreciation_due"]
        self.assertEqual(len(blockers), 1, [b["kind"] for b in pre_close_check(self.company, self.fy)])
        return blockers[0]

    def test_message_names_every_missing_month_after_the_last_posted_one(self):
        # الأصل دخل الخدمة في أكتوبر، شُغّل إهلاكه حتى أكتوبر فقط،
        # فالناقص نوفمبر وديسمبر — والرسالة لازم تسمّيهما بالاسم.
        self._asset(start=datetime.date(2024, 10, 1))
        run_monthly_depreciation(self.company, 2024, 10, user=self.user)

        blocker = self._depreciation_blocker()
        self.assertIn("2024-11", blocker["title"])
        self.assertIn("2024-12", blocker["title"])
        self.assertNotIn("2024-10", blocker["title"])
        self.assertIn("2024-11", blocker["hint"])
        self.assertIn("2024-12", blocker["hint"])
        self.assertIn("اقفل", blocker["hint"])
        self.assertIn("آخر شهر مُرحَّل: 2024-10", blocker["items"][0]["detail"])

    def test_message_says_nothing_posted_when_the_asset_never_ran(self):
        self._asset(start=datetime.date(2024, 12, 1))

        blocker = self._depreciation_blocker()
        self.assertIn("2024-01", blocker["title"])
        self.assertIn("2024-12", blocker["title"])
        self.assertIn("لم يُرحَّل له إهلاك بعد", blocker["items"][0]["detail"])

    def test_blocker_clears_once_the_last_month_of_the_year_is_posted(self):
        self._asset(start=datetime.date(2024, 10, 1))
        run_monthly_depreciation(self.company, 2024, 10, user=self.user)
        self.assertTrue([b for b in pre_close_check(self.company, self.fy) if b["kind"] == "depreciation_due"])

        run_monthly_depreciation(self.company, 2024, 11, user=self.user)
        run_monthly_depreciation(self.company, 2024, 12, user=self.user)

        self.assertEqual([b for b in pre_close_check(self.company, self.fy) if b["kind"] == "depreciation_due"], [])
