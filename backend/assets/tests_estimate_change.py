"""تغيير تقدير إهلاك مؤرخ بعد الاقتناء — أثر مستقبلي فقط + تدقيق."""

import datetime
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from assets.models import Asset, AssetCategory, AssetDepreciation, AssetEstimateChange
from assets.services import (
    acquire_asset_cash,
    change_asset_estimate,
    depreciation_schedule,
    next_asset_code,
    resolve_asset_accounts,
    run_monthly_depreciation,
    seed_asset_categories,
)
from assets.tests_methods import gl_balance, make_company
from core.services import create_fiscal_year
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction
from accounting.services import get_account


class AssetEstimateChangeTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        create_fiscal_year(self.company, 2026)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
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

    def _asset(self, cost="120000", life=60, salvage="0"):
        accounts = resolve_asset_accounts(self.company, category=self.category)
        asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=self.category,
            code=next_asset_code(self.company),
            name_ar="معدة تقدير",
            acquisition_date=datetime.date(2026, 1, 1),
            depreciation_start_date=datetime.date(2026, 1, 1),
            original_cost=Decimal(cost),
            base_cost=Decimal(cost),
            salvage_value=Decimal(salvage),
            useful_life_months=life,
            asset_account=accounts["asset_account"],
            accumulated_depreciation_account=accounts["accumulated_depreciation_account"],
            depreciation_expense_account=accounts["depreciation_expense_account"],
            disposal_gain_account=accounts["disposal_gain_account"],
            disposal_loss_account=accounts["disposal_loss_account"],
        )
        acquire_asset_cash(asset, self.cash.pk, user=self.user)
        return Asset.objects.get(pk=asset.pk)

    def test_salvage_change_prospective_example(self):
        # 120,000 / 60 شهرًا / تخريدية صفر = 2,000 شهريًا.
        asset = self._asset()
        for month in (1, 2, 3):
            run_monthly_depreciation(self.company, 2026, month, user=self.user)
        asset.refresh_from_db()
        self.assertEqual(asset.accumulated_depreciation, Decimal("6000"))
        self.assertEqual(asset.net_book_value, Decimal("114000"))

        record = change_asset_estimate(
            asset,
            effective_date=datetime.date(2026, 4, 1),
            reason="ارتفعت القيمة السوقية للخردة",
            new_salvage_value=Decimal("30000"),
            user=self.user,
        )
        # لقطة تدقيق كاملة، والأقساط السابقة لا تُمس.
        self.assertEqual(record.old_salvage_value, Decimal("0"))
        self.assertEqual(record.new_salvage_value, Decimal("30000"))
        self.assertEqual(record.old_remaining_life_months, Decimal("57.00"))
        self.assertEqual(record.new_remaining_life_months, Decimal("57.00"))
        self.assertEqual(record.book_value_at_effective, Decimal("114000"))
        self.assertEqual(record.accumulated_at_effective, Decimal("6000"))
        self.assertEqual(record.previous_monthly_amount, Decimal("2000"))
        # (114,000 − 30,000) / 57 = 1,473.68
        self.assertEqual(record.new_monthly_amount, Decimal("1473.68"))
        self.assertEqual(record.created_by, self.user)
        asset.refresh_from_db()
        self.assertEqual(asset.salvage_value, Decimal("30000"))
        self.assertEqual(asset.accumulated_depreciation, Decimal("6000"))

        run_monthly_depreciation(self.company, 2026, 4, user=self.user)
        asset.refresh_from_db()
        self.assertEqual(asset.accumulated_depreciation, Decimal("7473.68"))
        # مصروف الإهلاك في الدفتر = المجمع (لا قيد للحدث بذاته).
        self.assertEqual(gl_balance(self.company, "6400"), Decimal("7473.68"))
        schedule = depreciation_schedule(asset, as_of=datetime.date(2026, 4, 30))
        self.assertEqual(Decimal(schedule["units"][0]["monthly_amount"]), Decimal("1473.68"))

    def test_direct_edit_after_acquisition_rejected(self):
        asset = self._asset()
        for payload in (
            {"salvage_value": "30000"},
            {"useful_life_months": 36},
            {"declining_rate": "150"},
            {"total_units": "5000"},
        ):
            response = self.client.patch(f"/api/assets/assets/{asset.pk}/", payload, format="json")
            self.assertEqual(response.status_code, 400, payload)
        asset.refresh_from_db()
        self.assertEqual(asset.salvage_value, Decimal("0"))
        self.assertEqual(asset.useful_life_months, 60)

    def test_api_change_and_history(self):
        asset = self._asset()
        run_monthly_depreciation(self.company, 2026, 1, user=self.user)
        response = self.client.post(
            f"/api/assets/assets/{asset.pk}/change-estimate/",
            {
                "effective_date": "2026-02-01",
                "reason": "إعادة تقدير العمر",
                "new_remaining_life_months": 29,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(Decimal(response.data["old_remaining_life_months"]), Decimal("59.00"))
        # (118,000 − 0) / 29 = 4,068.97
        self.assertEqual(Decimal(response.data["new_monthly_amount"]), Decimal("4068.97"))
        history = self.client.get(f"/api/assets/assets/{asset.pk}/estimate-changes/")
        self.assertEqual(history.status_code, 200)
        self.assertEqual(len(history.data), 1)
        self.assertEqual(history.data[0]["reason"], "إعادة تقدير العمر")
        run_monthly_depreciation(self.company, 2026, 2, user=self.user)
        asset.refresh_from_db()
        self.assertEqual(asset.accumulated_depreciation, Decimal("6068.97"))
        self.assertEqual(asset.useful_life_months, 30)

    def test_retroactive_reasonless_and_noop_rejected(self):
        asset = self._asset()
        run_monthly_depreciation(self.company, 2026, 1, user=self.user)
        # سريان داخل فترة مرحّلة: مرفوض.
        with self.assertRaises(ValueError):
            change_asset_estimate(
                asset,
                effective_date=datetime.date(2026, 1, 15),
                reason="رجعي",
                new_salvage_value=Decimal("1000"),
                user=self.user,
            )
        # بلا سبب: مرفوض.
        with self.assertRaises(ValueError):
            change_asset_estimate(
                asset,
                effective_date=datetime.date(2026, 2, 1),
                reason="  ",
                new_salvage_value=Decimal("1000"),
                user=self.user,
            )
        # بلا تغيير فعلي: مرفوض.
        with self.assertRaises(ValueError):
            change_asset_estimate(
                asset,
                effective_date=datetime.date(2026, 2, 1),
                reason="لا شيء",
                new_salvage_value=Decimal("0"),
                user=self.user,
            )
        # تخريدية فوق القيمة الدفترية: مرفوضة.
        with self.assertRaises(ValueError):
            change_asset_estimate(
                asset,
                effective_date=datetime.date(2026, 2, 1),
                reason="مبالغة",
                new_salvage_value=Decimal("119000"),
                user=self.user,
            )
        self.assertEqual(AssetEstimateChange.objects.count(), 0)


class EstimateChangeDocumentMatchesLedgerTests(TestCase):
    """مستند تغيير التقدير لازم يقول نفس القسط اللي الدفتر شحنه.

    مسار أول تغيير تقدير كان بيحسب العمر المتبقي كسريًا (44.9) فيطلع
    «القسط القديم» في المستند 2004.45 بينما الدفتر شحن 2000.00 لنفس
    الشهر — رقم في مستند يخالف الدفتر (قرار 2026-12-20: شهور صحيحة).
    """

    def setUp(self):
        self.company, self.branch, self.user = make_company()
        for year in (2020, 2021, 2022):
            create_fiscal_year(self.company, year)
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
            transaction_date=datetime.date(2020, 1, 17),
            description="تمويل",
        )
        seed_asset_categories(self.company)
        self.category = AssetCategory.objects.get(company=self.company, code="equipment")
        accounts = resolve_asset_accounts(self.company, category=self.category)
        asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=self.category,
            code=next_asset_code(self.company),
            name_ar="معدة اقتناء نص الشهر",
            acquisition_date=datetime.date(2020, 1, 17),
            depreciation_start_date=datetime.date(2020, 1, 17),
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
        self.asset = Asset.objects.get(pk=asset.pk)

    def test_first_estimate_change_document_matches_the_ledger(self):
        for month in range(1, 13):
            run_monthly_depreciation(self.company, 2020, month, user=self.user)
        for month in (1, 2, 3):
            run_monthly_depreciation(self.company, 2021, month, user=self.user)
        march = AssetDepreciation.objects.get(asset=self.asset, period_date=datetime.date(2021, 3, 31))
        self.assertEqual(march.amount, Decimal("2000.00"))

        # سريان 1 أبريل: المسافة الكسرية بلا حارس اليوم تعطي 45.53 شهرًا
        # (‏14.4667 منقضية بدل 15)، والصحيح 45 شهرًا.
        record = change_asset_estimate(
            self.asset,
            effective_date=datetime.date(2021, 4, 1),
            reason="مراجعة العمر الإنتاجي",
            new_remaining_life_months=40,
            user=self.user,
        )
        self.assertEqual(record.old_remaining_life_months, Decimal("45.00"))
        self.assertEqual(record.previous_monthly_amount, march.amount)
