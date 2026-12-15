"""FA-01: جدول الإهلاك يُقفل على القيمة التخريدية بالضبط في آخر شهر من العمر.

القسط الشهري يُقرَّب إلى قرشين، والقسمة قد لا تنتهي (120000 − 10000 على
60 شهرًا = 1833.333…): مجموع 60 قسطًا مقرَّبًا 109999.80 لا 110000.00،
فتبقى القيمة الدفترية 10000.20 والتخريدية 10000 — والفارق كان ينزل
ربحًا/خسارة في قائمة الدخل عند الاستبعاد. الشهر الأخير من العمر صار
تسوية: قسطه = المتبقي فوق التخريدية، فينتهي الجدول على التخريدية.

ويغطي الملف المسارين الآخرين اللذين يمرّان بالقسط نفسه: القسط المتناقص
(لا يبلغ التخريدية أصلًا) وإعادة التقييم (تعيد اشتقاق القسط من القيمة
الدفترية الجديدة على العمر المتبقي، فتحمل التقريب نفسه).
"""

import datetime
from decimal import Decimal

from django.test import TestCase, override_settings

from accounting.services import effective_journal_lines, get_account
from assets.models import Asset, AssetCategory, AssetDepreciation
from assets.services import (
    acquire_asset_cash,
    depreciation_schedule,
    dispose_asset,
    next_asset_code,
    record_revaluation,
    resolve_asset_accounts,
    run_monthly_depreciation,
    seed_asset_categories,
)
from assets.tests_methods import gl_balance, make_company
from core.services import create_fiscal_year
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction

START = datetime.date(2026, 1, 1)
YEARS = (2026, 2027, 2028, 2029, 2030)


def month_seq(year, month, count):
    for _ in range(count):
        yield year, month
        month += 1
        if month > 12:
            month = 1
            year += 1


@override_settings(TEST_TODAY=datetime.date(2035, 12, 31))  # بعد نهاية جدول 60 شهرًا: كل الأقساط واقعة
class DepreciationClosingTests(TestCase):
    def setUp(self):
        self.company, self.branch, self.user = make_company()
        for year in YEARS:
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
            transaction_date=START,
            description="تمويل",
        )
        seed_asset_categories(self.company)
        self.category = AssetCategory.objects.get(company=self.company, code="equipment")

    def _asset(self, method="STRAIGHT_LINE", cost="120000", life=60, salvage="10000", **extra):
        accounts = resolve_asset_accounts(self.company, category=self.category)
        asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=self.category,
            code=next_asset_code(self.company),
            name_ar="معدة إهلاك",
            acquisition_date=START,
            depreciation_start_date=START,
            original_cost=Decimal(cost),
            base_cost=Decimal(cost),
            salvage_value=Decimal(salvage),
            useful_life_months=life,
            depreciation_method=method,
            asset_account=accounts["asset_account"],
            accumulated_depreciation_account=accounts["accumulated_depreciation_account"],
            depreciation_expense_account=accounts["depreciation_expense_account"],
            disposal_gain_account=accounts["disposal_gain_account"],
            disposal_loss_account=accounts["disposal_loss_account"],
            **extra,
        )
        acquire_asset_cash(asset, self.cash.pk, user=self.user)
        return Asset.objects.get(pk=asset.pk)

    def _run_months(self, count, year=2026, month=1):
        for y, m in month_seq(year, month, count):
            run_monthly_depreciation(self.company, y, m, user=self.user)

    def _charges(self, asset):
        return list(
            AssetDepreciation.objects.filter(asset=asset, component=None)
            .order_by("period_date")
            .values_list("amount", flat=True)
        )

    def test_straight_line_sixty_months_closes_exactly_on_salvage(self):
        asset = self._asset(cost="120000", life=60, salvage="10000")
        self._run_months(60)
        asset.refresh_from_db()
        charges = self._charges(asset)
        # 59 شهرًا بالقسط المقرَّب، والشهر الستون تسوية الفارق.
        self.assertEqual(len(charges), 60)
        self.assertEqual(set(charges[:59]), {Decimal("1833.33")})
        self.assertEqual(charges[59], Decimal("1833.53"))
        self.assertEqual(sum(charges, Decimal("0")), Decimal("110000.00"))
        self.assertEqual(asset.accumulated_depreciation, Decimal("110000.00"))
        self.assertEqual(asset.net_book_value, Decimal("10000.00"))
        # الدفاتر تتبع السجل: مصروف الإهلاك ومجمع الإهلاك.
        self.assertEqual(gl_balance(self.company, "6400"), Decimal("110000.00"))
        self.assertEqual(gl_balance(self.company, "1410"), Decimal("-110000.00"))
        # شهر بعد انقضاء العمر: لا قسط ولا سطر جديد.
        result = run_monthly_depreciation(self.company, 2031, 1, user=self.user)
        self.assertEqual(result["assets_posted"], 0)
        self.assertEqual(Decimal(result["total_amount"]), Decimal("0"))
        self.assertEqual(len(self._charges(asset)), 60)

    def test_declining_balance_closes_exactly_on_salvage_at_end_of_life(self):
        asset = self._asset(method="DECLINING_BALANCE", cost="120000", life=60, salvage="10000", declining_rate=100)
        self._run_months(60)
        asset.refresh_from_db()
        charges = self._charges(asset)
        # القسط المتناقص لا يبلغ التخريدية بنفسه؛ الشهر الأخير يقفل الفارق.
        self.assertEqual(sum(charges[:-1], Decimal("0")), asset.accumulated_depreciation - charges[-1])
        self.assertEqual(sum(charges, Decimal("0")), Decimal("110000.00"))
        self.assertEqual(asset.accumulated_depreciation, Decimal("110000.00"))
        self.assertEqual(asset.net_book_value, Decimal("10000.00"))
        self.assertEqual(gl_balance(self.company, "1410"), Decimal("-110000.00"))
        self.assertEqual(gl_balance(self.company, "6400"), Decimal("110000.00"))
        result = run_monthly_depreciation(self.company, 2031, 1, user=self.user)
        self.assertEqual(result["assets_posted"], 0)

    def test_declining_balance_schedule_projection_closes_at_end_of_life(self):
        asset = self._asset(method="DECLINING_BALANCE", cost="120000", life=60, salvage="10000", declining_rate=100)
        unit = depreciation_schedule(asset, as_of=START)["units"][0]
        self.assertEqual(len(unit["projection"]), 60)
        total = sum((Decimal(row["amount"]) for row in unit["projection"]), Decimal("0"))
        self.assertEqual(total, Decimal("110000.00"))

    def test_disposal_at_end_of_life_has_no_residual_in_profit_or_loss(self):
        asset = self._asset(cost="120000", life=60, salvage="10000")
        self._run_months(60)
        asset.refresh_from_db()
        disposal = dispose_asset(
            asset,
            disposal_date=datetime.date(2030, 12, 31),
            proceeds=Decimal("10000"),
            treasury_account_id=self.cash.pk,
            user=self.user,
        )
        # البيع بالتخريدية: لا ربح ولا خسارة من بقايا تقريب.
        self.assertEqual(disposal.gain, Decimal("0"))
        self.assertEqual(disposal.loss, Decimal("0"))
        self.assertEqual(disposal.net_book_value, Decimal("10000"))
        self.assertEqual(gl_balance(self.company, "1400"), Decimal("0"))
        self.assertEqual(gl_balance(self.company, "1410"), Decimal("0"))

    def test_revaluation_rebases_rate_and_still_closes_on_salvage(self):
        asset = self._asset(cost="120000", life=60, salvage="10000")
        self._run_months(12)
        asset.refresh_from_db()
        # 110001 على 48 شهرًا متبقية = 2291.6875 ← 2291.69… التقريب يترك فارقًا.
        adjustment = record_revaluation(
            asset, new_book_value=Decimal("110001"), event_date=datetime.date(2026, 12, 31), user=self.user
        )
        asset.refresh_from_db()
        # القيد متوازن، والسجل مطابق له: القيمة الدفترية = الجديدة بالضبط.
        lines = list(adjustment.journal_entry.lines.all())
        self.assertEqual(
            sum((line.debit for line in lines), Decimal("0")), sum((line.credit for line in lines), Decimal("0"))
        )
        self.assertEqual(asset.net_book_value, Decimal("110001.00"))
        self.assertEqual(gl_balance(self.company, "1400"), asset.original_cost)
        self.assertEqual(gl_balance(self.company, "1400") + gl_balance(self.company, "1410"), Decimal("110001.00"))
        self._run_months(48, year=2027, month=1)
        asset.refresh_from_db()
        # القسط المعاد اشتقاقه 100001/48 = 2083.354 ← 2083.35؛ الشهر الأخير يقفل الفارق.
        charges = self._charges(asset)[12:]
        self.assertEqual(charges[0], Decimal("2083.35"))
        self.assertEqual(charges[-1], Decimal("2083.55"))
        self.assertEqual(asset.accumulated_depreciation, asset.original_cost - Decimal("10000.00"))
        self.assertEqual(asset.net_book_value, Decimal("10000.00"))
        self.assertEqual(gl_balance(self.company, "1400") + gl_balance(self.company, "1410"), Decimal("10000.00"))
        self.assertEqual(gl_balance(self.company, "3210"), Decimal("-12000.96"))
        total_debit = sum((line.debit for line in effective_journal_lines(self.company)), Decimal("0"))
        total_credit = sum((line.credit for line in effective_journal_lines(self.company)), Decimal("0"))
        self.assertEqual(total_debit, total_credit)

    def test_revaluation_down_keeps_register_consistent_and_closes_on_salvage(self):
        asset = self._asset(cost="120000", life=60, salvage="10000")
        self._run_months(12)
        asset.refresh_from_db()
        adjustment = record_revaluation(
            asset, new_book_value=Decimal("60000"), event_date=datetime.date(2026, 12, 31), user=self.user
        )
        asset.refresh_from_db()
        lines = list(adjustment.journal_entry.lines.all())
        self.assertEqual(
            sum((line.debit for line in lines), Decimal("0")), sum((line.credit for line in lines), Decimal("0"))
        )
        # لا احتياطي سابق: النقص كله على مصروف الإهلاك، والتكلفة تنقص بالفرق نفسه.
        self.assertEqual(
            [(line.account.code, line.debit, line.credit) for line in lines],
            [("6400", Decimal("38000.04"), Decimal("0.00")), ("1400", Decimal("0.00"), Decimal("38000.04"))],
        )
        self.assertEqual(asset.net_book_value, Decimal("60000.00"))
        self.assertEqual(gl_balance(self.company, "1400"), asset.original_cost)
        self.assertEqual(gl_balance(self.company, "1400") + gl_balance(self.company, "1410"), Decimal("60000.00"))
        self._run_months(48, year=2027, month=1)
        asset.refresh_from_db()
        self.assertEqual(asset.accumulated_depreciation, asset.original_cost - Decimal("10000.00"))
        self.assertEqual(asset.net_book_value, Decimal("10000.00"))
        self.assertEqual(gl_balance(self.company, "1400") + gl_balance(self.company, "1410"), Decimal("10000.00"))
