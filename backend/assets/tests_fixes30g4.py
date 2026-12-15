"""fixes30 G4: عكس قيد الإهلاك لا يترك الشهر مرحّلًا في السجل."""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import effective_journal_lines, get_account, reverse_journal, seed_default_chart
from assets.models import Asset, AssetCategory, AssetDepreciation
from assets.services import (
    acquire_asset_cash,
    due_depreciation,
    next_asset_code,
    resolve_asset_accounts,
    run_monthly_depreciation,
    seed_asset_categories,
)
from core.models import User
from core.services import create_company_with_setup, create_fiscal_year
from core.testing import unique_company_name
from modules.services import activate_core_modules
from permissions.services import assign_role, seed_default_roles
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction


class ReversedDepreciationRerunTests(TestCase):
    def setUp(self):
        self.company = create_company_with_setup(name=unique_company_name(), currency_code="EGP", country="EG")
        seed_default_chart(self.company)
        activate_core_modules(self.company)
        roles = seed_default_roles(self.company)
        self.branch = self.company.branches.filter(is_main=True).first()
        self.user = User.objects.create_user(
            username="admin", password="x", role=User.Role.ADMIN, company=self.company, branch=self.branch
        )
        assign_role(self.user, roles["admin"], self.company, self.branch)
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

    def _asset(self):
        accounts = resolve_asset_accounts(self.company, category=self.category)
        asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=self.category,
            code=next_asset_code(self.company),
            name_ar="معدة اختبار",
            acquisition_date=datetime.date(2026, 1, 1),
            depreciation_start_date=datetime.date(2026, 1, 1),
            original_cost=Decimal("12000"),
            base_cost=Decimal("12000"),
            salvage_value=Decimal("0"),
            useful_life_months=12,
            asset_account=accounts["asset_account"],
            accumulated_depreciation_account=accounts["accumulated_depreciation_account"],
            depreciation_expense_account=accounts["depreciation_expense_account"],
            disposal_gain_account=accounts["disposal_gain_account"],
            disposal_loss_account=accounts["disposal_loss_account"],
        )
        acquire_asset_cash(asset, self.cash.pk, user=self.user)
        return Asset.objects.get(pk=asset.pk)

    def _gl(self, code):
        lines = effective_journal_lines(self.company).filter(account__code=code)
        return sum((line.debit - line.credit for line in lines), Decimal("0"))

    def _run_january_then_reverse(self, asset):
        result = run_monthly_depreciation(self.company, 2026, 1, user=self.user)
        self.assertEqual(result["assets_posted"], 1, result)
        self.assertEqual(Decimal(result["total_amount"]), Decimal("1000.00"), result)
        row = AssetDepreciation.objects.get(asset=asset, period_date=datetime.date(2026, 1, 31))
        reverse_journal(row.journal_entry, created_by=self.user)
        asset.refresh_from_db()
        self.assertEqual(asset.accumulated_depreciation, Decimal("0.00"))
        self.assertEqual(self._gl("6400"), Decimal("0.00"))
        self.assertEqual(self._gl("1410"), Decimal("0.00"))

    def test_reverse_january_then_rerun_january_and_february(self):
        asset = self._asset()
        self._run_january_then_reverse(asset)

        due = due_depreciation(self.company, datetime.date(2026, 1, 31))
        self.assertEqual([row["amount"] for row in due], [Decimal("1000.00")])

        january = run_monthly_depreciation(self.company, 2026, 1, user=self.user)
        self.assertEqual(january["assets_posted"], 1, january)
        self.assertEqual(Decimal(january["total_amount"]), Decimal("1000.00"), january)
        asset.refresh_from_db()
        self.assertEqual(asset.accumulated_depreciation, Decimal("1000.00"))

        february = run_monthly_depreciation(self.company, 2026, 2, user=self.user)
        self.assertEqual(february["assets_posted"], 1, february)
        self.assertEqual(Decimal(february["total_amount"]), Decimal("1000.00"), february)
        asset.refresh_from_db()
        self.assertEqual(asset.accumulated_depreciation, Decimal("2000.00"))
        self.assertEqual(self._gl("6400"), Decimal("2000.00"))
        self.assertEqual(self._gl("1410"), Decimal("-2000.00"))

    def test_reverse_january_then_february_catches_up_both_months(self):
        asset = self._asset()
        self._run_january_then_reverse(asset)

        february = run_monthly_depreciation(self.company, 2026, 2, user=self.user)
        self.assertEqual(february["assets_posted"], 1, february)
        self.assertEqual(Decimal(february["total_amount"]), Decimal("2000.00"), february)
        asset.refresh_from_db()
        self.assertEqual(asset.accumulated_depreciation, Decimal("2000.00"))
        self.assertEqual(self._gl("6400"), Decimal("2000.00"))
        self.assertEqual(self._gl("1410"), Decimal("-2000.00"))
