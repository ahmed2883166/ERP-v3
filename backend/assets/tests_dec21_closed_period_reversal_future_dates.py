"""أصول ١٨ (عكس التعديل مع أقساط لاحقة في فترة مقفلة) + حارس التاريخ المستقبلي.

الأول: `reverse_asset_adjustment` كان يعيد حساب الأقساط اللاحقة بقيد تصحيح
بتاريخ القسط نفسه؛ قسط في فترة مقفلة ⇒ `_check_period_open` يرفض القيد ⇒
العكس كله يرجع. المطلوب: العكس ينجح، وقيد التصحيح يُؤرَّخ بأول فترة مفتوحة.

الثاني: `dispose_component` و`replace_component` كانا يقبلان تاريخًا مستقبليًا
(`_as_date` بلا `assert_not_future`)، بخلاف الاستبعاد الكامل للأصل.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from core.models import Period
from accounting.services import get_account
from assets.models import Asset, AssetAdjustment, AssetCategory, AssetComponent
from assets.services import (
    acquire_asset_cash,
    dispose_component,
    next_asset_code,
    record_revaluation,
    replace_component,
    resolve_asset_accounts,
    reverse_asset_adjustment,
    run_monthly_depreciation,
    seed_asset_categories,
)
from assets.tests_methods import make_company
from core.services import create_fiscal_year
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction


class AssetReversalClosedPeriodTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        self.fy = create_fiscal_year(self.company, 2026)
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

    def _asset(self):
        accounts = resolve_asset_accounts(self.company, category=self.category)
        asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=self.category,
            code=next_asset_code(self.company),
            name_ar="معدة فترة مقفلة",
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

    def _close_month(self, month):
        period = Period.objects.get(fiscal_year=self.fy, start_date__month=month, start_date__year=2026)
        period.is_closed = True
        period.save(update_fields=["is_closed"])

    def test_reversal_succeeds_when_a_later_installment_period_is_closed(self):
        for month in (1, 2, 3):
            run_monthly_depreciation(self.company, 2026, month, user=self.user)
        # مارس مقفلة (إقفال شهر مفرد) وفبراير مفتوحة: قيد تصحيح قسط مارس
        # كان يرفض العملية كلها قبل الإصلاح (التعديل والعكس كلاهما).
        self._close_month(3)
        adjustment = record_revaluation(self.asset, Decimal("150000"), datetime.date(2026, 2, 1), user=self.user)
        self.assertIsInstance(adjustment, AssetAdjustment)
        reversal = reverse_asset_adjustment(
            adjustment, user=self.user, reason="تقييم خاطئ", event_date=datetime.date(2026, 2, 5)
        )
        self.assertIsNotNone(reversal.journal_entry_id)
        # قيود التصحيح كلها في فترة مفتوحة (أبريل) لا في فبراير/مارس المقفلة.
        from accounting.models import JournalEntry

        corrections = JournalEntry.objects.filter(company=self.company, source_type="asset_depreciation_correction")
        self.assertTrue(corrections.exists())
        # كل قيد تصحيح في فترة **مفتوحة** — لا في فترة مقفلة.
        from accounting.services import period_open_for

        for entry in corrections:
            self.assertTrue(period_open_for(self.company, entry.entry_date), entry.entry_date)

    def test_component_disposal_rejects_a_future_date(self):
        component = AssetComponent.objects.create(
            asset=self.asset,
            name_ar="جزء",
            original_cost=Decimal("10000"),
            salvage_value=Decimal("0"),
            useful_life_months=60,
            depreciation_start_date=datetime.date(2026, 1, 1),
        )
        future = datetime.date(2027, 5, 1)
        with self.assertRaisesMessage(ValueError, "المستقبل"):
            dispose_component(self.asset, component, future, Decimal("0"), user=self.user)
        component.refresh_from_db()
        self.assertEqual(component.status, AssetComponent.Status.ACTIVE)

    def test_component_replacement_rejects_a_future_date(self):
        component = AssetComponent.objects.create(
            asset=self.asset,
            name_ar="جزء قديم",
            original_cost=Decimal("10000"),
            salvage_value=Decimal("0"),
            useful_life_months=60,
            depreciation_start_date=datetime.date(2026, 1, 1),
        )
        with self.assertRaisesMessage(ValueError, "المستقبل"):
            replace_component(
                self.asset,
                component,
                replacement_date=datetime.date(2027, 5, 1),
                new_code="NEW-1",
                new_name="جزء جديد",
                new_cost=Decimal("12000"),
                new_life_months=60,
                purchase_source="cash",
                treasury_account_id=self.cash.pk,
                user=self.user,
            )
        component.refresh_from_db()
        self.assertEqual(component.status, AssetComponent.Status.ACTIVE)
