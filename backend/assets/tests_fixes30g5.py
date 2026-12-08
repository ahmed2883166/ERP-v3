"""fixes30 G5 — عكس قيد الاستبعاد مباشرة من دفتر اليومية.

العكس العام يجب أن يزامن مستند الاستبعاد وحالة الأصل/المكوّن
والتكلفة والخزينة، تمامًا كمسار ``reverse_disposal``، وعكس قيد
العكس يعيد تطبيق الاستبعاد.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account, reverse_journal
from assets.models import Asset, AssetCategory, AssetComponent
from assets.services import (
    acquire_asset_cash,
    dispose_asset,
    dispose_component,
    next_asset_code,
    resolve_asset_accounts,
    run_monthly_depreciation,
    seed_asset_categories,
)
from assets.tests_methods import gl_balance, make_company
from core.services import create_fiscal_year
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction


class DirectDisposalJournalReversalTests(TestCase):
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

    def _asset(self, *, base="120000"):
        accounts = resolve_asset_accounts(self.company, category=self.category)
        asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=self.category,
            code=next_asset_code(self.company),
            name_ar="معدة اختبار",
            acquisition_date=datetime.date(2026, 1, 1),
            depreciation_start_date=datetime.date(2026, 1, 1),
            original_cost=Decimal("120000"),
            base_cost=Decimal(base),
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

    def test_direct_whole_disposal_reversal_restores_asset_and_depreciation(self):
        asset = self._asset()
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

        reversal = reverse_journal(disposal.journal_entry, created_by=self.user)

        asset.refresh_from_db()
        disposal.refresh_from_db()
        self.cash.refresh_from_db()
        self.assertEqual(asset.status, Asset.Status.ACTIVE)
        self.assertIsNone(asset.disposed_at)
        self.assertIsNone(asset.disposal_proceeds)
        self.assertIsNone(asset.disposal_journal)
        self.assertEqual(disposal.reversal_journal_id, reversal.pk)
        self.assertEqual(disposal.reversed_by_id, self.user.pk)
        self.assertIsNotNone(disposal.reversed_at)
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("120000"))
        self.assertEqual(gl_balance(self.company, "1410"), Decimal("-2000"))
        self.assertEqual(self.cash.current_balance, cash_before)

        # عاد الأصل لأهلية الإهلاك في الشهر التالي.
        run_monthly_depreciation(self.company, 2026, 2, user=self.user)
        asset.refresh_from_db()
        self.assertEqual(asset.accumulated_depreciation, Decimal("4000"))
        self.assertEqual(gl_balance(self.company, "1410"), Decimal("-4000"))

    def test_direct_component_disposal_reversal_restores_component_and_cost(self):
        asset = self._asset(base="0")
        comp_a = AssetComponent.objects.create(
            asset=asset, code="A", name_ar="مكوّن أ", original_cost=Decimal("60000"), useful_life_months=60
        )
        AssetComponent.objects.create(
            asset=asset, code="B", name_ar="مكوّن ب", original_cost=Decimal("60000"), useful_life_months=60
        )
        run_monthly_depreciation(self.company, 2026, 1, user=self.user)
        disposal = dispose_component(
            asset, comp_a, disposal_date=datetime.date(2026, 1, 31), proceeds=Decimal("0"), user=self.user
        )
        asset.refresh_from_db()
        self.assertEqual(asset.original_cost, Decimal("60000"))

        reversal = reverse_journal(disposal.journal_entry, created_by=self.user)

        asset.refresh_from_db()
        comp_a.refresh_from_db()
        disposal.refresh_from_db()
        self.assertEqual(comp_a.status, AssetComponent.Status.ACTIVE)
        self.assertIsNone(comp_a.disposed_at)
        self.assertEqual(asset.status, Asset.Status.ACTIVE)
        self.assertEqual(asset.original_cost, Decimal("120000"))
        asset.check_cost_consistent()
        self.assertEqual(disposal.reversal_journal_id, reversal.pk)
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("120000"))
        self.assertEqual(gl_balance(self.company, "1410"), -asset.accumulated_depreciation)

    def test_reversing_the_reversal_reapplies_whole_disposal(self):
        asset = self._asset()
        disposal = dispose_asset(
            asset,
            disposal_date=datetime.date(2026, 1, 31),
            proceeds=Decimal("100000"),
            treasury_account_id=self.cash.pk,
            user=self.user,
        )
        self.cash.refresh_from_db()
        cash_after_disposal = self.cash.current_balance
        reversal = reverse_journal(disposal.journal_entry, created_by=self.user)

        reverse_journal(reversal, created_by=self.user)

        asset.refresh_from_db()
        disposal.refresh_from_db()
        self.cash.refresh_from_db()
        self.assertEqual(asset.status, Asset.Status.DISPOSED)
        self.assertEqual(asset.disposed_at, datetime.date(2026, 1, 31))
        self.assertEqual(asset.disposal_proceeds, Decimal("100000"))
        self.assertEqual(asset.disposal_journal_id, disposal.journal_entry_id)
        self.assertFalse(disposal.is_reversed)
        self.assertIsNone(disposal.reversed_at)
        self.assertIsNone(disposal.reversed_by)
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("0"))
        self.assertEqual(self.cash.current_balance, cash_after_disposal)
