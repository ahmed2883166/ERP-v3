"""AST-5: عكس قسط الإهلاك كان بتاريخ التنفيذ فيتضاعف مصروف الشهر التاريخي.

القسط القديم يبقى في شهره، والعكس يقع في شهر التنفيذ، وإعادة الترحيل
في الشهر التاريخي: النتيجة مصروف مضاعف في التاريخي وعكس معلّق في شهر
لاحق. العكس بتاريخ القسط نفسه يجعل الشهر التاريخي يحمل القسط الصحيح
وحده، ولا يترك أثرًا في شهر التنفيذ.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.models import Period
from accounting.services import effective_journal_lines, get_account
from assets.models import Asset, AssetCategory
from assets.services import (
    acquire_asset_cash,
    dispose_asset,
    next_asset_code,
    resolve_asset_accounts,
    run_monthly_depreciation,
    seed_asset_categories,
)
from assets.tests_methods import make_company
from core.services import create_fiscal_year
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction


def month_expense(company, year, month):
    start = datetime.date(year, month, 1)
    end = datetime.date(year, month, 28 if month == 2 else 30)
    if month in (1, 3, 5, 7, 8, 10, 12):
        end = datetime.date(year, month, 31)
    lines = effective_journal_lines(company).filter(
        account__code="6400", entry__entry_date__gte=start, entry__entry_date__lte=end
    )
    return sum((line.debit - line.credit for line in lines), Decimal("0"))


class ReversalDateTests(TestCase):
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

    def test_closed_installment_month_refuses_the_reversal(self):
        # شهر القسط مقفول: العكس بتاريخه كان يقع صامتًا في شهر التنفيذ
        # فيتضاعف المصروف التاريخي. المطلوب رفض صريح برسالة.
        accounts = resolve_asset_accounts(self.company, category=self.category)
        asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=self.category,
            code=next_asset_code(self.company),
            name_ar="معدة شهر مقفول",
            acquisition_date=datetime.date(2026, 1, 1),
            depreciation_start_date=datetime.date(2026, 1, 1),
            original_cost=Decimal("120000"),
            base_cost=Decimal("120000"),
            salvage_value=Decimal("0"),
            useful_life_months=60,
            asset_account=accounts["asset_account"],
            accumulated_depreciation_account=accounts["accumulated_depreciation_account"],
            depreciation_expense_account=accounts["depreciation_expense_account"],
            disposal_gain_account=accounts["disposal_gain_account"],
            disposal_loss_account=accounts["disposal_loss_account"],
        )
        acquire_asset_cash(asset, self.cash.pk, user=self.user)
        asset = Asset.objects.get(pk=asset.pk)
        run_monthly_depreciation(self.company, 2026, 1, user=self.user)
        Period.objects.filter(
            fiscal_year__company=self.company,
            start_date__lte=datetime.date(2026, 1, 15),
            end_date__gte=datetime.date(2026, 1, 15),
        ).update(is_closed=True)

        with self.assertRaises(ValueError) as caught:
            dispose_asset(asset, datetime.date(2026, 1, 15), Decimal("0"), user=self.user)
        self.assertIn("مقفلة", str(caught.exception))

    def test_disposal_reversal_lands_in_the_installment_month(self):
        accounts = resolve_asset_accounts(self.company, category=self.category)
        asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=self.category,
            code=next_asset_code(self.company),
            name_ar="معدة استبعاد",
            acquisition_date=datetime.date(2026, 1, 1),
            depreciation_start_date=datetime.date(2026, 1, 1),
            original_cost=Decimal("120000"),
            base_cost=Decimal("120000"),
            salvage_value=Decimal("0"),
            useful_life_months=60,
            asset_account=accounts["asset_account"],
            accumulated_depreciation_account=accounts["accumulated_depreciation_account"],
            depreciation_expense_account=accounts["depreciation_expense_account"],
            disposal_gain_account=accounts["disposal_gain_account"],
            disposal_loss_account=accounts["disposal_loss_account"],
        )
        acquire_asset_cash(asset, self.cash.pk, user=self.user)
        asset = Asset.objects.get(pk=asset.pk)
        run_monthly_depreciation(self.company, 2026, 1, user=self.user)
        self.assertEqual(month_expense(self.company, 2026, 1), Decimal("2000.00"))

        # استبعاد في نص يناير: القسط الشهري يغطي أيامًا بعد تاريخ الحدث،
        # فيُعكس ويُعاد ترحيل المستحق حتى 15 يناير فقط.
        dispose_asset(asset, datetime.date(2026, 1, 15), Decimal("0"), user=self.user)

        # يناير يحمل المستحق الفعلي حتى تاريخ الاستبعاد وحده، لا القسط
        # الكامل + الجزئي، ولا عكس معلّق في شهر التنفيذ.
        self.assertEqual(month_expense(self.company, 2026, 1), Decimal("967.74"))
        self.assertEqual(month_expense(self.company, 2026, 12), Decimal("0"))
