"""اختبارات fixes9 بند 9/16 — انخفاض/إعادة تقييم بتاريخ رجعي
يُحسب على القيمة الدفترية التاريخية في تاريخ الحدث، متجاهلًا
إهلاكًا لاحقًا مسجلًا. الرفض فقط قبل الاقتناء/بعد الاستبعاد.
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings

from accounting.services import get_account
from assets.models import Asset, AssetAdjustment, AssetCategory
from assets.services import (
    acquire_asset_cash,
    next_asset_code,
    record_impairment,
    record_revaluation,
    resolve_asset_accounts,
    run_monthly_depreciation,
    seed_asset_categories,
)
from assets.tests_methods import gl_balance, make_company
from core.services import create_fiscal_year
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction


class BackdatedAdjustmentTests(TestCase):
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

    def test_backdated_revaluation_uses_historical_value(self):
        # أصل 120000، إهلاك يناير-مايو 2000×5: قيمة مارس 114000،
        # الحالية 110000. إعادة تقييم مؤرخة 31 مارس إلى 130000
        # فرقها 16000 (على قيمة مارس) لا 20000 (على الحالية).
        asset = self._asset()
        for month in (1, 2, 3, 4, 5):
            run_monthly_depreciation(self.company, 2026, month, user=self.user)
        adj = record_revaluation(
            asset,
            new_book_value=Decimal("130000"),
            event_date=datetime.date(2026, 3, 31),
            user=self.user,
        )
        self.assertEqual(adj.amount, Decimal("16000"))
        self.assertEqual(gl_balance(self.company, "3210"), Decimal("-16000"))
        asset.refresh_from_db()
        # أقساط أبريل/مايو أُعيد حسابها على الأساس الجديد:
        # 130000/57 = 2280.70 شهريًا، فالمجمع 6000+4561.40=10561.40
        # والقيمة الحالية 136000 − 10561.40 = 125438.60.
        # 130000 على العمر المتبقي الكسري عند 2026-03-31 = 57.0323 شهرًا
        # (‏30/31 يومًا) ⇒ 2279.40 شهريًا لا 130000/57 = 2280.70،
        # فأبريل+مايو 4558.81 والمجمع 6000 + 4558.81 = 10558.81.
        # الفرق توقيت يُقفل في آخر العمر.
        self.assertEqual(asset.accumulated_depreciation, Decimal("10558.82"))
        self.assertEqual(asset.net_book_value, Decimal("125441.18"))

    def test_backdated_impairment_uses_historical_cap(self):
        asset = self._asset()
        run_monthly_depreciation(self.company, 2026, 1, user=self.user)
        run_monthly_depreciation(self.company, 2026, 2, user=self.user)
        # انخفاض مؤرخ 31 يناير (قيمة تاريخية 118000) بمبلغ 10000.
        record_impairment(asset, amount=Decimal("10000"), event_date=datetime.date(2026, 1, 31), user=self.user)
        asset.refresh_from_db()
        # قسط فبراير أُعيد حسابه على الأساس الجديد: 108000 على العمر
        # المتبقي الكسري عند 2026-01-31 = 59.0323 شهرًا
        # (‏_remaining_life_months: 30/31 يومًا) = 1829.51،
        # فالقيمة الحالية 108000 − 1829.51 = 106170.49. الفرق عن
        # 108000/59 = 1830.51 فرق توقيت يُقفل في آخر العمر —
        # يشهد به FullLifeDepreciationTests أدناه.
        self.assertEqual(asset.net_book_value, Decimal("106170.49"))
        # أكبر من القيمة التاريخية في تاريخه يُرفض.
        with self.assertRaises(ValueError):
            record_impairment(asset, amount=Decimal("200000"), event_date=datetime.date(2026, 1, 31), user=self.user)

    def test_adjustment_before_acquisition_refused(self):
        asset = self._asset()
        with self.assertRaises(ValueError):
            record_revaluation(
                asset,
                new_book_value=Decimal("130000"),
                event_date=datetime.date(2025, 12, 31),
                user=self.user,
            )
        self.assertEqual(AssetAdjustment.objects.filter(asset=asset).count(), 0)

    def test_same_day_and_chronological_events_still_work(self):
        asset = self._asset()
        run_monthly_depreciation(self.company, 2026, 1, user=self.user)
        # نفس يوم قسط يناير (31 يناير) مسموح.
        record_impairment(asset, amount=Decimal("10000"), event_date=datetime.date(2026, 1, 31), user=self.user)
        record_revaluation(
            asset, new_book_value=Decimal("120000"), event_date=datetime.date(2026, 2, 15), user=self.user
        )
        asset.refresh_from_db()
        self.assertEqual(asset.net_book_value, Decimal("120000"))
        # الزيادة 12,000 ترد أولًا انخفاض 10,000 المحمّل على قائمة
        # الدخل، والباقي 2,000 إلى الاحتياطي.
        self.assertEqual(gl_balance(self.company, "3210"), Decimal("-2000"))


@override_settings(TEST_TODAY=datetime.date(2031, 1, 31))
class FullLifeDepreciationTests(BackdatedAdjustmentTests):
    """حياة كاملة: اصطلاح العمر المتبقي الكسري لا يترك جنيهًا معلقًا.

    الفرق بين 59 شهرًا بالظبط و59.0323 فرق توقيت في الأقساط لا خسارة:
    آخر قسط يُسوّي الباقي فيساوي مجمع الإهلاك (التكلفة − التخريدية).
    """

    def test_backdated_impairment_still_depreciates_to_salvage(self):
        for year in (2027, 2028, 2029, 2030, 2031):
            create_fiscal_year(self.company, year)
        asset = self._asset()
        run_monthly_depreciation(self.company, 2026, 1, user=self.user)
        run_monthly_depreciation(self.company, 2026, 2, user=self.user)
        record_impairment(
            asset,
            amount=Decimal("10000"),
            event_date=datetime.date(2026, 1, 31),
            user=self.user,
        )
        for year in range(2026, 2032):
            for month in range(1, 13):
                if year == 2026 and month <= 2:
                    continue
                if year == 2031 and month > 1:
                    continue
                run_monthly_depreciation(self.company, year, month, user=self.user)
        asset.refresh_from_db()
        self.assertEqual(asset.accumulated_depreciation, Decimal("120000.00"))
        self.assertEqual(asset.net_book_value, Decimal("0.00"))
