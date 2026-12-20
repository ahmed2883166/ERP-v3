"""بند ١٨: عكس إعادة تقييم أصل لا يعيد سجل الأصل.

`record_revaluation` يعدّل تكلفة الوحدة (`_apply_cost_change`) فيصير
`base_cost`/`original_cost` على القيمة الجديدة. `reverse_asset_adjustment`
كان يعكس القيد فقط: الأستاذ يرجع والسجل يبقى على التكلفة المعدّلة، فتُحسب
الإهلاكات اللاحقة على أساس لا وجود له في الدفاتر. هنا نثبت أن العكس يعيد
السجل، وأن إلغاء العكس يعيد أثر التقييم كاملًا.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from assets.models import Asset, AssetCategory
from assets.services import (
    acquire_asset_cash,
    next_asset_code,
    record_impairment,
    record_revaluation,
    resolve_asset_accounts,
    reverse_adjustment_reversal,
    reverse_asset_adjustment,
    seed_asset_categories,
)
from assets.tests_methods import gl_balance, make_company
from core.services import create_fiscal_year
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction


class RevaluationReversalRecordTests(TestCase):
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
        self.asset = self._asset()
        self.today = datetime.date(2026, 6, 1)

    def _asset(self):
        accounts = resolve_asset_accounts(self.company, category=self.category)
        asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=self.category,
            code=next_asset_code(self.company),
            name_ar="معدة عكس تقييم",
            acquisition_date=datetime.date(2026, 1, 1),
            depreciation_start_date=datetime.date(2026, 1, 1),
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
        acquire_asset_cash(asset, self.cash.pk, user=self.user)
        return Asset.objects.get(pk=asset.pk)

    def _record(self):
        asset = Asset.objects.get(pk=self.asset.pk)
        return asset.base_cost, asset.original_cost

    def test_reversing_upward_revaluation_restores_asset_record(self):
        adjustment = record_revaluation(self.asset, Decimal("150000"), self.today, user=self.user)
        self.assertEqual(self._record(), (Decimal("150000.00"), Decimal("150000.00")))

        reverse_asset_adjustment(adjustment, user=self.user, reason="إعادة تقييم خاطئة")

        self.assertEqual(self._record(), (Decimal("120000.00"), Decimal("120000.00")))
        self.assertEqual(gl_balance(self.company, self.asset.asset_account.code), Decimal("120000.00"))

    def test_reversing_downward_revaluation_restores_asset_record(self):
        adjustment = record_revaluation(self.asset, Decimal("90000"), self.today, user=self.user)
        self.assertEqual(self._record(), (Decimal("90000.00"), Decimal("90000.00")))

        reverse_asset_adjustment(adjustment, user=self.user, reason="تقييم بالنقص خاطئ")

        self.assertEqual(self._record(), (Decimal("120000.00"), Decimal("120000.00")))

    def test_reversing_impairment_leaves_cost_untouched(self):
        # الاضمحلال لا يغيّر التكلفة (يخفض القيمة عبر المجمع) — العكس لا يمسّها.
        adjustment = record_impairment(self.asset, Decimal("20000"), self.today, user=self.user)
        self.assertEqual(self._record(), (Decimal("120000.00"), Decimal("120000.00")))

        reverse_asset_adjustment(adjustment, user=self.user, reason="اضمحلال بالخطأ")

        self.assertEqual(self._record(), (Decimal("120000.00"), Decimal("120000.00")))

    def test_undoing_the_reversal_reapplies_the_revaluation_cost(self):
        adjustment = record_revaluation(self.asset, Decimal("150000"), self.today, user=self.user)
        reversal = reverse_asset_adjustment(adjustment, user=self.user, reason="خطأ")
        self.assertEqual(self._record(), (Decimal("120000.00"), Decimal("120000.00")))

        reverse_adjustment_reversal(reversal, user=self.user, reason="العكس نفسه خطأ")

        self.assertEqual(self._record(), (Decimal("150000.00"), Decimal("150000.00")))
