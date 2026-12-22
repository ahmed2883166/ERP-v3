"""بند ٣١ (تقرير المطعم ٦ سنوات) — عكس إعادة التقييم ما يرجّعش معدل الإهلاك.

العرض في التقرير: بعد عكس إعادة تقييم استمر القسط ١٣٣٣.٣٣/شهر بدل ١٠٠٠،
فصار مجمع نهاية السنة أكبر بـ٣,٩٩٩.٩٦. المفروض: الأصل يرجع لأساسه الأصلي،
فالقسط اللاحق يرجع ١٠٠٠ بالضبط.

هذا الاختبار يثبت الحالة بأرقام التقرير على الكود الحالي (بعد 7e5ce0d):
عكس التقييم يلغي حدثه في محرك الإهلاك، فالقسط اللاحق ١٠٠٠ لا ١٣٣٣.٣٣.
"""

import datetime
from decimal import Decimal

from django.test import TestCase

from accounting.services import get_account
from assets.models import Asset, AssetCategory, AssetDepreciation
from assets.services import (
    acquire_asset_cash,
    next_asset_code,
    record_revaluation,
    resolve_asset_accounts,
    reverse_asset_adjustment,
    run_monthly_depreciation,
    seed_asset_categories,
)
from assets.tests_methods import make_company
from core.services import create_fiscal_year
from treasury.models import TreasuryAccount
from treasury.services import post_treasury_transaction


class RevaluationReversalRestoresTheRateTests(TestCase):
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
        accounts = resolve_asset_accounts(self.company, category=self.category)
        # ٢٤٠٠٠ على ٢٤ شهرًا = قسط ١٠٠٠/شهر.
        self.asset = Asset.objects.create(
            company=self.company,
            branch=self.branch,
            category=self.category,
            code=next_asset_code(self.company),
            name_ar="معدة إعادة تقييم",
            acquisition_date=datetime.date(2026, 1, 1),
            depreciation_start_date=datetime.date(2026, 1, 1),
            original_cost=Decimal("24000"),
            base_cost=Decimal("24000"),
            useful_life_months=24,
            **accounts,
        )
        acquire_asset_cash(self.asset, self.cash.id, user=self.user)
        run_monthly_depreciation(self.company, 2026, 1, user=self.user)
        run_monthly_depreciation(self.company, 2026, 2, user=self.user)

    def _installment(self, month):
        return AssetDepreciation.objects.get(
            asset=self.asset, period_date=datetime.date(2026, month, 28) if month == 2 else None
        )

    def _month_amount(self, month):
        rows = AssetDepreciation.objects.filter(asset=self.asset, period_date__year=2026, period_date__month=month)
        return sum((row.amount for row in rows), Decimal("0"))

    def test_the_installment_returns_to_the_original_after_reversing_the_revaluation(self):
        # إعادة تقييم ترفع القيمة الدفترية إلى ٣٠٠٠٠: التكلفة تصير ٣٢٠٠٠،
        # والقسط المتبقي على ٢٢ شهرًا يرتفع فوق ١٠٠٠ (١٣٦٣.٦٤).
        adjustment = record_revaluation(self.asset, Decimal("30000"), datetime.date(2026, 3, 1), user=self.user)
        run_monthly_depreciation(self.company, 2026, 3, user=self.user)
        self.assertGreater(self._month_amount(3), Decimal("1000.00"))

        reverse_asset_adjustment(
            adjustment, user=self.user, reason="إعادة تقييم خاطئة", event_date=datetime.date(2026, 3, 1)
        )

        # بعد العكس: الأصل رجع ٢٤٠٠٠ والقسط اللاحق ١٠٠٠ لا ١٣٣٣.٣٣.
        self.asset.refresh_from_db()
        self.assertEqual(self.asset.original_cost, Decimal("24000.00"))
        run_monthly_depreciation(self.company, 2026, 4, user=self.user)
        self.assertEqual(self._month_amount(4), Decimal("1000.00"))
        # المجمع بعد أربعة أشهر = ٤٠٠٠ بالضبط (لا ٤٣٣٣.٣٣).
        total = sum(
            (row.amount for row in AssetDepreciation.objects.filter(asset=self.asset)),
            Decimal("0"),
        )
        self.assertEqual(total, Decimal("4000.00"))
